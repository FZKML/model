"""Attempts that are cut off at any point, and what the stores say afterwards (#166, #168)."""

import json
import os
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any
from unittest import mock

import fzkml_common.ledger as ledger_module
import trust_boundary.store as store_module
from fzkml_common import ContractError, canonical, verify
from fzkml_common.ledger import connect
from fzkml_common.ledger import transaction as real_transaction
from gateway import Message, Recovery, metrics_payload
from gateway.attempts import ATTEMPT, NOTHING, OPEN
from gateway.gateway import RECEIPT
from gateway.mock import MockProvider
from gateway.provider import Call, Reply
from gateway_support import ANSWER, PUBLIC, GatewayWorld, verify_model_once
from observability import Budget, Metrics
from support import digest, reseal
from trust_support import T1

PROMPT, SAID = "PROMPT-CANARY-7f3a", "ANSWER-CANARY-91cd"
ASK = (Message("user", PROMPT + " hello", PUBLIC),)
AFTER = "2030-01-01T00:02:00Z"
"""The deadline of an attempt that started at T1."""
KILLED = 77
PROVIDER = ("count", "complete")


class Watched(MockProvider):
    """Writes down each contact in a file, so that it outlives the process."""

    def __init__(self, world: "RecoveryWorld", script: Any = ()) -> None:
        super().__init__(world.identity, script)
        self.log = world.log

    def count(self, call: Call, step: Callable[[], None] = lambda: None) -> int:
        self._note("count")
        return super().count(call, step)

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        self._note("complete")
        self.calls.append(call)
        words: Any = self.script.pop(0) if self.script else SAID + " fine"
        if isinstance(words, Reply):
            return words
        step()
        return Reply(self.identity, "stop", words, (), 2, len(words.split()))

    def _note(self, name: str) -> None:
        with self.log.open("a") as out:
            out.write(name + "\n")


class RecoveryWorld(GatewayWorld):
    def __init__(self, directory: Path) -> None:
        self.paths = directory / "store.db", directory / "ledger.db"
        self.log = directory / "provider.log"
        self.log.touch()
        self.waits: tuple[float, float] | None = None
        super().__init__(*map(str, self.paths))
        self.asked = self.profile()
        self.renew(200)
        self.restart()

    def restart(self) -> None:
        """What a new process has: the files, and nothing else."""
        self.store.db, self.ledger.db = map(connect, self.paths)
        self.store.records.db = self.store.db
        self.budget = Budget(self.store.records, "inference", 1 << 30)
        self.now, self.ticks = T1, []

    def contacts(self) -> list[str]:
        return self.log.read_text().split()

    def ready(self, **changes: Any) -> tuple[Any, Any]:
        request = self.ask_model(self.asked, ASK, **changes)
        return request, self.permit(request)

    def go(self, request: Any, decision: Any, script: Any = (), provider: Any = None, **options: Any) -> Any:
        self.used = self.gateway(provider=provider or Watched(self, script), budget=self.budget, **options)
        if self.waits:
            self.used.poll_seconds, self.used.grace_seconds = self.waits
        return self.used.infer(request, ASK, profile=self.asked, decision=decision, model=self.proof)

    def recovery(self) -> Recovery:
        return Recovery(self.gateway(provider=Watched(self), budget=self.budget))

    def dump(self) -> bytes:
        return b"".join(
            repr(tuple(row)).encode() for db in (self.store.db, self.ledger.db)
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            for row in db.execute(f"SELECT * FROM {table}").fetchall()
        )


class RecoveryCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.world = RecoveryWorld(Path(directory.name))
        self.addCleanup(self.world.close)

    def attempts(self, request: Any) -> list[dict[str, Any]]:
        return [item["payload"] for item in self.world.recovery().attempts.of(request["envelope"]["digest"])]

    def held(self, number: int = -1) -> dict[str, Any]:
        found: dict[str, Any] = self.world.store.records.history("metrics.reservation")[number]["payload"]
        return found

    def settlement(self, decision: Any) -> dict[str, Any]:
        found = self.world.recovery().books.settlement(decision["envelope"]["digest"])
        assert found is not None
        settled: dict[str, Any] = found["payload"]
        return settled

    def code(self, call: Callable[[], Any]) -> str:
        with self.assertRaises(ContractError) as caught:
            call()
        return caught.exception.code


class KilledTest(RecoveryCase):
    """A process is really ended, before and after every commit and every call to the provider."""

    def setUp(self) -> None:
        super().setUp()
        verify_model_once(self.world)
        self.world.verifier.qualified(*self.world.proof, T1)  # Here, so that no child has to repeat it.

    def cut(self, at: int, before: bool, request: Any, decision: Any) -> tuple[bool, list[str]]:
        """Run in a child that dies at event number ``at``. Returns whether it died, and each event that lasts."""
        note = self.world.log.with_name("events")
        note.write_text("")
        child = os.fork()
        if not child:
            try:
                self._child(at, before, request, decision, note)
            finally:
                os._exit(3)
        status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
        self.assertIn(status, (0, KILLED))
        self.world.restart()
        return status == KILLED, note.read_text().split()

    def _child(self, at: int, before: bool, request: Any, decision: Any, note: Path) -> None:
        world, seen = self.world, 0
        world.restart()

        @contextmanager
        def event(name: str) -> Iterator[None]:
            nonlocal seen
            mine, seen = seen, seen + 1
            changes = world.store.db.total_changes + world.ledger.db.total_changes
            if mine == at and before:
                os._exit(KILLED)
            yield
            if mine == at:
                os._exit(KILLED)
            if name in PROVIDER or changes != world.store.db.total_changes + world.ledger.db.total_changes:
                with note.open("a") as out:
                    out.write(f"{mine}:{name}\n")

        @contextmanager
        def transaction(db: Any) -> Iterator[None]:
            if db.in_transaction:
                yield
                return
            with event("governance" if db is world.store.db else "product"), real_transaction(db):
                yield

        def around(name: str, call: Callable[..., Any]) -> Callable[..., Any]:
            def run(*values: Any) -> Any:
                with event(name):
                    return call(*values)
            return run

        gateway = world.gateway(provider=Watched(world), budget=world.budget)
        gateway._count = around("count", gateway._count)  # type: ignore[method-assign]
        gateway._call = around("complete", gateway._call)  # type: ignore[method-assign]
        with mock.patch.object(ledger_module, "transaction", transaction), mock.patch.object(
            store_module, "transaction", transaction
        ):
            result = gateway.infer(request, ASK, profile=world.asked, decision=decision, model=world.proof)
        os._exit(0 if result.state == "COMPLETED" else 4)

    def test_every_point(self) -> None:
        world, seen = self.world, set()
        died, events = self.cut(-1, True, *world.ready())
        self.assertFalse(died)
        names = [item.split(":")[1] for item in events]
        # Six states and the last one with its receipt, the hold, the redemption, and what the end does to both.
        self.assertEqual((names.count("product"), names.count("governance")), (6, 4))
        self.assertEqual([name for name in names if name in PROVIDER], ["count", "complete"])
        for before in (True, False):
            for item in events:
                at, where = item.split(":")
                request, decision = world.ready()
                earlier = len(world.contacts())
                with self.subTest(at=at, before=before, where=where):
                    died, _ = self.cut(int(at), before, request, decision)
                    self.assertTrue(died)
                    seen.add(self.check(request, decision, world.contacts()[earlier:]))
        # Each state was the last one stored before some death.
        self.assertEqual(seen, {None, *OPEN, "SETTLED"})
        self.assertNotIn(PROMPT.encode(), world.dump())
        self.assertNotIn(SAID.encode(), world.dump())

    def check(self, request: Any, decision: Any, contacts: list[str]) -> str | None:
        world = self.world
        name = decision["envelope"]["digest"]
        self.assertLessEqual(contacts.count("complete"), 1)
        reached = next((item["state"] for item in self.attempts(request)), None)
        before = world.contacts()

        # Too early: it could still be running.
        early = world.recovery().recover(T1)
        self.assertEqual((len(early.ended), len(early.waiting)), (0, int(reached in OPEN)))
        first = world.recovery().recover(AFTER, stopped=True)
        self.assertEqual((len(first.ended), first.waiting, first.failed), (int(reached in OPEN), (), {}))
        stored = world.dump()
        world.restart()
        self.assertEqual(world.recovery().recover(AFTER).ended, ())
        self.assertEqual(world.dump(), stored)
        self.assertEqual(world.contacts(), before)

        self.assertFalse(world.broker.unsettled(name))
        attempts = self.attempts(request)
        if reached is None:
            # Nothing was promised, so the decision can still be used.
            self.assertEqual((attempts, contacts), ([], []))
            self.assertEqual(world.go(request, decision).state, "COMPLETED")
            return None
        (item,) = attempts
        ends = {"COUNTING": "CANCELLED", "GENERATING": "INDETERMINATE", "SETTLED": "SETTLED"}
        self.assertEqual(item["state"], ends.get(reached, "CANCELLED"))
        self.assertIsNotNone(world.ledger.get(item["receipt"]))
        cost = {"SETTLED": 9, "COUNTING": None, "GENERATING": None}.get(reached, 0)
        self.assertEqual(None if item["usage"] is None else item["usage"]["cost_microunits"], cost)
        # Unknown stays unknown, and its highest cost stays held.
        if world.recovery().books.hold(self._head(request)) is not None:
            held = self.held()
            self.assertEqual((held["state"], held["charged"]), ("OPEN", 5000) if cost is None else ("SETTLED", cost))
        else:
            self.assertEqual(reached, "CREATED")
        if world.recovery().books.redeemed(name):
            used = self.settlement(decision)["used"]
            self.assertEqual(None if used is None else used["cost_microunits"], cost)
        else:
            self.assertIn(reached, ("CREATED", "RESERVED"))
        # The same decision never works twice, and an unknown outcome is not asked again.
        self.assertEqual(world.go(request, decision).reason, "capability_replayed")
        if reached in ("GENERATING", "SETTLED"):
            again = world.go(request, world.permit(request)).reason
            self.assertEqual(again, "unresolved_attempt" if reached == "GENERATING" else "already_answered")
        self.assertEqual(world.contacts(), before)
        return str(reached)

    def _head(self, request: Any) -> Any:
        return self.world.recovery().attempts.of(request["envelope"]["digest"])[-1]


class LifecycleTest(RecoveryCase):
    def test_states_in_order(self) -> None:
        request, decision = self.world.ready()
        result = self.world.go(request, decision)
        history = [item["payload"] for item in self.world.ledger.history(ATTEMPT)]
        self.assertEqual([item["state"] for item in history], [*OPEN, "SETTLED"])
        self.assertEqual({item["decision"] for item in history}, {decision["envelope"]["digest"]})
        last = history[-1]
        self.assertEqual(last["usage"], {
            "input_tokens": 2, "output_tokens": 2, "output_bytes": len(SAID + " fine"), "cost_microunits": 9,
        })
        self.assertEqual(last["receipt"], result.record["envelope"]["digest"])
        self.assertEqual((self.held()["state"], self.held()["charged"]), ("SETTLED", 9))
        self.assertEqual(self.settlement(decision)["used"]["tokens"], 4)
        self.assertEqual(set(result.seconds), {"authorize", "count", "generate", "settle"})

    def test_the_attempt_names_what_it_was_made_for(self) -> None:
        request, decision = self.world.ready()
        item = self.world.go(request, decision).attempt["payload"]
        self.assertEqual(
            (item["request"], item["profile"], item["build_digest"], item["lease"], item["reserved"], item["budget"]),
            (request["envelope"]["digest"], self.world.asked["record"]["envelope"]["digest"],
             self.world.identity.build_digest, self.world.name, decision["payload"]["reserved"], "inference"),
        )

    def test_nothing_is_stored_or_spent_before_the_request_is_good(self) -> None:
        request, decision = self.world.ready(max_output_tokens=17)
        result = self.world.go(request, decision)
        self.assertEqual((result.reason, result.attempt), ("budget_exceeded", None))
        self.assertEqual((self.attempts(request), self.world.contacts()), ([], []))
        other, _ = self.world.ready()
        self.assertEqual(self.world.go(other, decision).reason, "resource_mismatch")
        self.assertEqual(self.attempts(other), [])

    def test_a_retry_is_another_attempt_with_its_own_decision(self) -> None:
        world = self.world
        request, decision = world.ready(response=ANSWER)
        first = world.go(request, decision, ["not the shape"])
        self.assertEqual((first.reason, first.attempt["payload"]["state"]), ("invalid_structured_output", "SETTLED"))
        self.assertEqual(world.go(request, decision, ['{"ok": true}']).reason, "capability_replayed")
        second = world.go(request, world.permit(request), ['{"ok": true}'])
        self.assertEqual((second.state, second.attempt["payload"]["number"]), ("COMPLETED", 2))
        self.assertEqual(world.go(request, world.permit(request)).reason, "already_answered")
        self.assertEqual(world.contacts(), ["count", "complete"] * 2)

    def test_the_budget_can_refuse_before_the_decision_is_spent(self) -> None:
        world = self.world
        world.budget.limit = 4999
        request, decision = world.ready()
        result = world.go(request, decision)
        self.assertEqual((result.reason, result.attempt["payload"]["state"]), ("budget_overrun", "CANCELLED"))
        self.assertEqual((result.attempt["payload"]["usage"], world.contacts()), (NOTHING, []))
        self.assertFalse(world.recovery().books.redeemed(decision["envelope"]["digest"]))

    def test_an_expired_or_ended_lease(self) -> None:
        world = self.world
        for change in (lambda: setattr(world, "now", "2030-01-01T00:30:00Z"), lambda: world.end(world.name)):
            request, decision = world.ready()
            change()
            result = world.go(request, decision)
            self.assertIn(result.reason, ("lease_expired", "lease_ended"))
            self.assertEqual((result.attempt["payload"]["state"], self.held()["charged"]), ("CANCELLED", 0))
            world.now = T1
        self.assertEqual(world.contacts(), [])

    def test_the_wrong_model_reports_no_usable_usage(self) -> None:
        world = self.world
        other = Reply(replace(world.identity, served_name="other"), "stop", SAID, (), 2, 1)
        request, decision = world.ready()
        item = world.go(request, decision, [other]).attempt["payload"]
        self.assertEqual((item["state"], item["reason"], item["usage"]), ("INDETERMINATE", "identity_mismatch", None))
        self.assertEqual(item["quarantined"]["bytes"], len(SAID))
        self.assertEqual((self.settlement(decision)["used"], self.held()["state"]), (None, "OPEN"))

    def test_more_than_allowed_is_charged_as_it_is(self) -> None:
        world = self.world
        request, decision = world.ready()
        result = world.go(request, decision, [Reply(world.identity, "stop", SAID, (), 2, 2000)])
        self.assertEqual((result.reason, result.text), ("budget_exceeded", None))
        self.assertEqual(self.held()["charged"], 6003)
        self.assertEqual(self.settlement(decision)["within_ceiling"], False)
        self.assertFalse(world.act(world.name).allowed)


class Silent(Watched):
    """Never calls ``step`` and does not end until it is let go."""

    WAITS = 0.02, 0.1  # Shorter than the defaults, or the tests would take long.

    def __init__(self, world: RecoveryWorld, where: str, then: Callable[[], Any] | None = None) -> None:
        """``then`` happens at the first check after the silence began."""
        super().__init__(world)
        self.world, self.where, self.then = world, where, then
        self.gone = threading.Event()

    def count(self, call: Call, step: Callable[[], None] = lambda: None) -> int:
        self._fall_silent("count")
        return super().count(call, step)

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        self._fall_silent("complete")
        return super().complete(call, step)

    def _fall_silent(self, where: str) -> None:
        if self.where == where:
            if self.then:
                self.world.ticks.append(self.then)
            self.gone.wait(30)

    def let_go(self) -> None:
        """Ends the silence and waits for the thread, which still writes to the folder of the test."""
        self.gone.set()
        for _, thread in self.world.used._abandoned:
            thread.join(30)
            assert not thread.is_alive()


class StoppedTest(RecoveryCase):
    def test_a_provider_without_progress_is_given_up_on(self) -> None:
        world = self.world
        world.waits = Silent.WAITS
        for where, state in (("count", "CANCELLED"), ("complete", "INDETERMINATE")):
            for reason, change in (
                ("lease_ended", lambda: world.end(world.name)),
                ("time_exceeded", lambda: setattr(world, "now", AFTER)),
                ("revoked", lambda: world.store.revoke(world.model["envelope"]["digest"])),
            ):
                with self.subTest(where=where, reason=reason):
                    if reason == "revoked" and where == "count":
                        continue  # Final for this model, so it comes last.
                    world.now = T1
                    world.renew()
                    provider = Silent(world, where, change)
                    request, decision = world.ready()
                    began = time.monotonic()
                    result = world.go(request, decision, provider=provider)
                    self.assertLess(time.monotonic() - began, 5)
                    item = result.attempt["payload"]
                    self.assertEqual((result.reason, result.state, item["state"]), (reason, "CANCELLED", state))
                    self.assertEqual((item["usage"], item["provider_stopped"]), (None, False))
                    # It may still be running, so nobody says that it stopped, and nothing else is asked.
                    self.assertTrue(world.broker.unsettled(decision["envelope"]["digest"]))
                    self.assertEqual(world.used.infer(
                        request, ASK, profile=world.asked, decision=decision, model=world.proof,
                    ).reason, "provider_busy")
                    self.assertEqual(world.recovery().recover(AFTER).waiting, (result.attempt["envelope"]["subject"]["id"],))
                    provider.let_go()
                    world.used._free(AFTER)
                    self.assertFalse(world.broker.unsettled(decision["envelope"]["digest"]))
                    self.assertIsNone(self.settlement(decision)["used"])
                    self.assertEqual(self.held()["state"], "OPEN")

    def test_the_time_limit_holds_when_the_clock_stands_still(self) -> None:
        world = self.world
        world.asked, world.waits = world.profile(timeout_seconds=1), Silent.WAITS
        request, decision = world.ready()
        provider = Silent(world, "complete")
        result = world.go(request, decision, provider=provider)
        provider.let_go()
        self.assertEqual(result.reason, "time_exceeded")

    def test_a_partial_answer_is_kept_away(self) -> None:
        world = self.world
        request, decision = world.ready()
        # The answer arrives, and the lease ends before it is accepted.
        world.ticks = [T1] * 5 + [lambda: world.end(world.name)]
        result = world.go(request, decision)
        item = result.attempt["payload"]
        self.assertEqual((result.reason, result.text, item["state"]), ("lease_ended", None, "CANCELLED"))
        self.assertEqual((item["generation"], item["usage"]), ("done", None))
        self.assertEqual(item["quarantined"]["bytes"], len(SAID + " fine"))
        self.assertNotIn(SAID.encode(), world.dump())
        self.assertNotIn(SAID, repr(result))


class ReconcileTest(RecoveryCase):
    USAGE = {"input_tokens": 2, "output_tokens": 10, "output_bytes": 40, "cost_microunits": 33}

    def cut_off(self, state: str = "GENERATING") -> tuple[Any, Any, str]:
        """An attempt whose process ended while the provider was generating."""
        world = self.world
        request, decision = world.ready()

        class Ended(BaseException):
            pass

        class Dies(Watched):
            def complete(self, call: Call, step: Callable[[], None]) -> Reply:
                self._note("complete")
                raise Ended

        with self.assertRaises(Ended):
            world.go(request, decision, provider=Dies(world))
        world.restart()
        self.assertEqual(self.attempts(request)[0]["state"], state)
        return request, decision, world.recovery().attempts.of(request["envelope"]["digest"])[0]["envelope"]["subject"]["id"]

    def test_a_late_answer_is_not_used(self) -> None:
        """Recovery was told that the process ended, and it had not."""
        world = self.world
        request, decision = world.ready()
        ended: list[Any] = []
        world.ticks = [T1] * 4 + [lambda: ended.append(world.recovery().recover(T1, stopped=True))]
        result = world.go(request, decision)
        self.assertEqual(len(ended[0].ended), 1)
        self.assertEqual((result.reason, result.state, result.text), ("attempt_superseded", "CANCELLED", None))
        self.assertEqual([item["state"] for item in self.attempts(request)], ["INDETERMINATE"])
        self.assertEqual((self.held()["state"], world.contacts()), ("OPEN", ["count", "complete"]))

    def test_recovery_between_two_steps_stops_the_call(self) -> None:
        world = self.world
        request, decision = world.ready()
        world.ticks = [T1, T1, lambda: world.recovery().recover(T1, stopped=True)]
        result = world.go(request, decision)
        self.assertEqual((result.reason, world.contacts()), ("attempt_superseded", ["count"]))

    def test_an_expired_call_holds_the_executor_until_a_confirmed_stop(self) -> None:
        world = self.world
        request, decision, name = self.cut_off()
        contacts = world.contacts()
        recovery = world.recovery()
        overdue = recovery.recover(AFTER)
        self.assertEqual(overdue.waiting, (name,))
        self.assertEqual(overdue.ended[0]["payload"]["state"], "INDETERMINATE")
        self.assertFalse(overdue.ended[0]["payload"]["provider_stopped"])
        self.assertTrue(world.broker.unsettled(decision["envelope"]["digest"]))
        self.assertEqual(recovery.recover(AFTER).waiting, (name,))
        self.assertEqual(self.held()["state"], "OPEN")
        self.assertEqual(world.go(request, world.permit(request)).reason, "unresolved_attempt")
        self.assertEqual(recovery.recover(AFTER, stopped=True).waiting, ())
        self.assertIsNone(self.settlement(decision)["used"])
        self.assertEqual(self.held()["state"], "OPEN")
        self.assertEqual(world.contacts(), contacts)
        self.assertEqual(recovery.recover(AFTER).ended, ())

    def test_stop_confirmation_is_scoped_to_one_attempt(self) -> None:
        world = self.world
        first_request, first_decision, first_name = self.cut_off()
        second_request, second_decision, second_name = self.cut_off()
        recovery = world.recovery()
        contacts = world.contacts()

        self.assertEqual(self.code(lambda: recovery.recover(T1, stopped=True, stopped_attempt=first_name)),
                         "invalid_stop_scope")
        self.assertEqual(self.code(lambda: recovery.recover(T1, stopped_attempt="unknown")), "unknown_attempt")
        result = recovery.recover(T1, stopped_attempt=first_name)
        self.assertEqual((len(result.ended), result.waiting), (1, (second_name,)))
        self.assertEqual(self.attempts(first_request)[0]["state"], "INDETERMINATE")
        self.assertEqual(self.attempts(second_request)[0]["state"], "GENERATING")
        self.assertFalse(world.broker.unsettled(first_decision["envelope"]["digest"]))
        self.assertTrue(world.broker.unsettled(second_decision["envelope"]["digest"]))

        overdue = recovery.recover(AFTER, stopped_attempt=first_name)
        self.assertEqual(overdue.waiting, (second_name,))
        self.assertFalse(overdue.ended[0]["payload"]["provider_stopped"])
        self.assertTrue(world.broker.unsettled(second_decision["envelope"]["digest"]))
        self.assertEqual(self.code(lambda: recovery.reconcile(second_name, self.USAGE, digest("e"), AFTER)),
                         "provider_stop_unconfirmed")
        self.assertEqual(recovery.recover(AFTER, stopped_attempt=second_name).waiting, ())
        before = world.dump()
        self.assertEqual(recovery.recover(AFTER, stopped_attempt=second_name).ended, ())
        self.assertEqual((world.dump(), world.contacts()), (before, contacts))
        self.assertEqual([self.held(index)["state"] for index in (0, 1)], ["OPEN", "OPEN"])

    def test_an_explicit_reconciliation(self) -> None:
        world = self.world
        request, _, name = self.cut_off()
        recovery = world.recovery()
        self.assertEqual(self.code(lambda: recovery.reconcile(name, self.USAGE, digest("e"), T1)), "unresolved_attempt")
        recovery.recover(AFTER, stopped=True)
        self.assertEqual((self.held()["state"], self.held()["charged"]), ("OPEN", 5000))
        head = recovery.reconcile(name, self.USAGE, digest("e"), AFTER)
        self.assertEqual((head["payload"]["state"], head["payload"]["settled_by"]), ("SETTLED", "reconciliation"))
        self.assertEqual((self.held()["state"], self.held()["charged"]), ("SETTLED", 33))
        stored = world.dump()
        # Told again, nothing happens. Told otherwise, it is refused.
        self.assertEqual(recovery.reconcile(name, self.USAGE, digest("e"), AFTER), head)
        for usage, evidence in (({**self.USAGE, "cost_microunits": 1}, digest("e")), (self.USAGE, digest("f"))):
            self.assertEqual(self.code(partial(recovery.reconcile, name, usage, evidence, AFTER)), "conflicting_settlement")
        recovery.recover(AFTER)
        self.assertEqual(world.dump(), stored)
        self.assertEqual(self.code(lambda: recovery.reconcile("inference:attempt:x/1", self.USAGE, digest("e"), T1)), "unknown_attempt")
        # Now that it is settled, a new decision may ask again.
        self.assertEqual(world.go(request, world.permit(request)).state, "COMPLETED")

    def test_a_bill_alone_does_not_confirm_that_the_provider_stopped(self) -> None:
        world = self.world
        request, decision, name = self.cut_off()
        recovery = world.recovery()
        recovery.recover(AFTER)
        self.assertEqual(
            self.code(lambda: recovery.reconcile(name, self.USAGE, digest("e"), AFTER)),
            "provider_stop_unconfirmed",
        )
        self.assertIsNone(self.attempts(request)[0]["usage"])
        self.assertTrue(world.broker.unsettled(decision["envelope"]["digest"]))
        self.assertEqual(self.held()["state"], "OPEN")
        recovery.recover(AFTER, stopped=True)
        self.assertEqual(recovery.reconcile(name, self.USAGE, digest("e"), AFTER)["payload"]["usage"], self.USAGE)

    def test_a_decision_revoked_within_the_same_second_keeps_no_result(self) -> None:
        world = self.world
        request, decision = world.ready()
        world.ticks = [T1] * 4 + [lambda: world.store.mark_revoked(decision["envelope"]["digest"])]
        result = world.go(request, decision)
        self.assertEqual((result.reason, result.state, result.text), ("revoked", "CANCELLED", None))
        self.assertEqual(world.contacts(), ["count", "complete"])
        self.assertIsNone(self.attempts(request)[0]["usage"])

    def test_a_measured_attempt_cannot_be_corrected(self) -> None:
        world = self.world
        head = world.go(*world.ready()).attempt
        name = head["envelope"]["subject"]["id"]
        self.assertEqual(
            self.code(lambda: world.recovery().reconcile(name, self.USAGE, digest("e"), T1)), "conflicting_settlement")

    def test_a_hold_that_somebody_else_settled(self) -> None:
        world = self.world
        request, _, name = self.cut_off()
        world.recovery().recover(AFTER, stopped=True)
        run = self.held()["run"]
        world.budget.settle(run, 1, 7, AFTER)
        self.assertEqual(
            self.code(lambda: world.recovery().reconcile(name, self.USAGE, digest("e"), AFTER)), "conflicting_settlement")
        self.assertEqual(self.held()["charged"], 7)
        self.assertIsNone(self.attempts(request)[0]["usage"])

    def test_without_the_budget_nothing_is_released(self) -> None:
        world = self.world
        _, _, name = self.cut_off()
        world.recovery().recover(AFTER, stopped=True)
        without = Recovery(world.gateway(provider=Watched(world)))
        self.assertEqual(self.code(lambda: without.reconcile(name, self.USAGE, digest("e"), AFTER)), "budget_unavailable")
        self.assertEqual(self.held()["state"], "OPEN")
        self.assertEqual(world.recovery().recover(AFTER).failed, {})
        self.assertEqual(self.held()["charged"], 33)

    def test_every_check_uses_one_store(self) -> None:
        self.assertEqual(
            self.code(lambda: self.world.gateway(budget=Budget(self.world.ledger, "x", 1))), "different_store")

    def test_states_cannot_be_skipped(self) -> None:
        world = self.world
        head = world.go(*world.ready()).attempt
        attempts = world.recovery().attempts
        self.assertEqual(self.code(lambda: attempts.advance(head, "GENERATING", T1)), "attempt_state")
        first = world.ledger.history(ATTEMPT)[0]
        self.assertEqual(self.code(lambda: attempts.advance(first, "GENERATING", T1)), "attempt_state")
        self.assertEqual(self.code(lambda: attempts.advance(first, "RESERVED", T1)), "attempt_superseded")
        for changes in ({"usage": None}, {"state": "INDETERMINATE"}, {"evidence": digest("e")}, {"settled_by": None}):
            changed = json.loads(canonical(head))
            changed["payload"].update(changes)
            with self.assertRaises(ContractError):
                verify(reseal(changed))


class AccountTest(RecoveryCase):
    def test_a_hundred_attempts_against_a_ledger_kept_by_hand(self) -> None:
        world = self.world
        verify_model_once(world)
        expected: dict[str, tuple[str, int | None]] = {}
        for number in range(105):
            request, decision = world.ready()
            name, kind = decision["envelope"]["digest"], number % 7
            words = " ".join(["word"] * (1 + number % 5))
            # Two words in, at 1.5 each, and 1 to 5 words out, at 3 each. Written here, not read back.
            cost = 3 + 3 * (1 + number % 5)
            if kind == 0:
                continue  # Allowed, and never begun.
            if kind == 1:
                world.go(request, decision, [unreadable()])
                expected[name] = "INDETERMINATE", None
            elif kind == 2:
                world.ticks = [T1] * 5 + [AFTER]
                world.go(request, decision, [words])
                world.now, world.ticks = T1, []
                expected[name] = "CANCELLED", None
            elif kind == 3:
                world.budget.limit, limit = 0, world.budget.limit
                world.go(request, decision, [words])
                world.budget.limit = limit
                expected[name] = "CANCELLED", 0
            else:
                self.assertEqual(world.go(request, decision, [words]).state, "COMPLETED")
                expected[name] = "SETTLED", cost
        found = world.recovery().account()
        self.assertEqual((len(found["attempts"]), found["unplanned"]), (105, []))
        rows = {row["decision"]: row for row in found["attempts"]}
        self.assertEqual(len(rows), 105)
        for name, row in rows.items():
            state, known = expected.get(name, ("NOT_STARTED", 0))
            self.assertEqual((row["state"], row["usage"] and row["usage"]["cost_microunits"]),
                             (state, known))
        unknown = sum(cost is None for _, cost in expected.values())
        total = sum(cost or 0 for _, cost in expected.values())
        self.assertEqual((unknown, total), (30, 540))
        self.assertEqual((found["unresolved"], found["known"]["cost_microunits"]), (unknown, total))
        self.assertEqual(found["unresolved_at_most_microunits"], 5000 * unknown)
        self.assertEqual(world.budget.charged(), total + 5000 * unknown)
        self.assertEqual(world.recovery().recover(AFTER).ended, ())

    def test_a_plan_from_elsewhere(self) -> None:
        world = self.world
        head = world.go(*world.ready()).attempt
        recovery = world.recovery()
        self.assertEqual(recovery.account([])["unplanned"], [head["envelope"]["subject"]["id"]])
        self.assertEqual(self.code(lambda: recovery.account([digest("1")] * 2)), "duplicate_attempt")

    def test_unknown_usage_reaches_the_metrics_as_missing(self) -> None:
        world = self.world
        metrics = Metrics(world.ledger)
        run = "run:" + "a" * 32
        for number, script in enumerate(([SAID], [unreadable()]), 1):
            attempt = world.go(*world.ready(), script).attempt
            payload = metrics_payload(attempt, run=run, number=number, task_class="analysis", milliseconds=1)
            metrics.receive("metrics.attempt", payload, T1)
        self.assertEqual(payload["usage"]["cost_microunits"], {"value": None, "basis": "missing"})
        self.assertEqual(world.ledger.count("metrics.attempt"), 2)
        opened = world.ledger.history(ATTEMPT)[0]
        self.assertEqual(
            self.code(lambda: metrics_payload(opened, run=run, number=1, task_class="analysis", milliseconds=1)),
            "unresolved_attempt")

    def test_receipts_are_one_per_attempt(self) -> None:
        world = self.world
        for script in ([SAID], [unreadable()], [SAID]):
            world.go(*world.ready(), script)
        receipts = {item["payload"]["receipt"] for item in world.recovery().attempts.latest()}
        self.assertEqual(len(receipts), 3)
        self.assertEqual(receipts, {item["envelope"]["digest"] for item in world.ledger.history(RECEIPT)})


def unreadable() -> Reply:
    """A reply that nobody can read, so its usage is unknown."""
    return Reply(None, "stop", SAID, (), -1, 1)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
