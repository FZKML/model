"""Executors that crash, stall or overrun, handover between writers, and the task audit (#20)."""

import json
import sqlite3
import tempfile
import threading
from pathlib import Path

from broker import Broker
from broker_support import LIMITS, NEXT, REPOSITORY, BrokerWorld, ceiling
from fzkml_common import Ledger
from support import ContractTest, digest
from trust_boundary import Gate
from trust_support import T1, T2

T1_90, T3 = "2030-01-01T00:02:30Z", "2030-01-01T00:03:00Z"
T3_1 = "2030-01-01T00:03:01Z"
RUN = {"operations": ["run_worker"], "worker_profile": "testing"}


class Execution(ContractTest):
    def setUp(self) -> None:
        self.world = BrokerWorld()
        self.addCleanup(self.world.close)
        self.broker = self.world.broker

    def settle(self, decision: str, outcome: str = "completed", now: str = T1, **used: int) -> dict:
        return self.broker.settle(decision, outcome=outcome, used=ceiling(**used), now=now)["payload"]


class Tracking(Execution):
    def test_writer_stops_when_the_base_moves_and_drains_before_handover(self) -> None:
        lease = self.world.lease(write=True)
        decision = self.world.start(lease)
        self.world.heads[REPOSITORY] = NEXT
        self.refused("stale_base", self.broker.alive, decision, T1_90)
        self.world.end(lease)
        request = {"write": True, "base_sha": NEXT, "paths": ["src/broker"]}
        self.assertEqual(self.world.acquire("second", **request).reason, "writer_draining")
        self.settle(decision, outcome="failed", now=T1)
        self.assertTrue(self.world.acquire("second", **request).allowed)

    def test_reader_can_continue_on_its_pinned_commit(self) -> None:
        lease = self.world.lease(**RUN)
        receipt = self.world.act(lease, operation="run_worker", paths=[], subject=digest("d")).receipt
        grant = self.broker.redeem(receipt, operation="run_worker", subject=digest("d"), now=T1, tracked=True)
        self.world.heads[REPOSITORY] = NEXT
        self.assertEqual(self.broker.alive(grant.decision, T1_90)["base_sha"], grant.lease["base_sha"])

    def test_a_silent_executor_loses_its_permission(self) -> None:
        lease = self.world.lease(write=True)
        decision = self.world.start(lease)
        # 120 seconds of silence are allowed, 121 are not, and waking up does not help.
        self.broker.require_live(lease, T3)
        self.refused("executor_stalled", self.broker.require_live, lease, T3_1)
        self.refused("executor_stalled", self.broker.alive, decision, T3_1)
        self.assertEqual(self.world.patch(lease, now=T3_1).reason, "executor_stalled")
        self.assertEqual(self.broker.sweep(T3_1), [lease])
        final = self.world.store.records.head("task.lease", lease)["payload"]
        self.assertEqual((final["state"], final["reason"]), ("REVOKED", "executor_stalled"))

    def test_signs_of_life_keep_it(self) -> None:
        lease = self.world.lease(write=True)
        decision = self.world.start(lease)
        self.assertEqual(self.broker.alive(decision, T1_90)["paths"], ["src/broker"])
        self.assertEqual(self.broker.sweep(T3_1), [])
        self.refused("clock_moved_back", self.broker.alive, decision, T1)
        self.refused("clock_moved_back", self.settle, decision)

    def test_untracked_executors_are_not_timed(self) -> None:
        lease = self.world.lease(write=True)
        receipt = self.world.patch(lease).receipt
        grant = self.broker.redeem(receipt, operation="propose_patch", subject=digest("d"), now=T1)
        self.broker.require_live(lease, T3_1)
        self.refused("unknown_decision", self.broker.alive, grant.decision, T1)
        self.refused("unknown_decision", self.settle, grant.decision)

    def test_alive_stops_for_every_reason_the_lease_does(self) -> None:
        for change, code in (
            (lambda world, lease, decision: world.end(lease), "lease_ended"),
            (lambda world, lease, decision: world.store.revoke(decision), "revoked"),
            (lambda world, lease, decision: world.store.revoke("agent:writer"), "revoked"),
            (lambda world, lease, decision: world.store.advance_epoch(world.ledger, "synthetic"), "stale_policy_epoch"),
            (lambda world, lease, decision: world.store.stop("incident:1"), "stopped"),
        ):
            with self.subTest(code):
                world = BrokerWorld()
                self.addCleanup(world.close)
                lease = world.lease(write=True)
                decision = world.start(lease)
                change(world, lease, decision)
                self.refused(code, world.broker.alive, decision, T1)

    def test_a_stalled_parent_stops_its_children(self) -> None:
        parent = self.world.lease(write=True)
        child = self.world.lease("second", parent=parent, budget={**dict.fromkeys(LIMITS, 0), "actions": 1})
        self.world.start(parent)
        self.assertEqual(self.world.act(child, "second", T3_1).reason, "executor_stalled")


class Settling(Execution):
    def test_once_and_repeatable(self) -> None:
        decision = self.world.start(self.world.lease(write=True), ceiling=ceiling(tokens=5))
        self.assertTrue(self.broker.unsettled(decision))
        first = self.settle(decision, tokens=5)
        self.assertFalse(self.broker.unsettled(decision) or self.broker.unsettled(digest("0")))
        self.assertEqual((first["permission"], first["within_ceiling"]), ("in_force", True))
        # Repeating the same report after a crash is safe. Changing it is not possible.
        self.assertEqual(self.settle(decision, now=T2, tokens=5), first)
        self.refused("already_settled", self.settle, decision, tokens=4)
        self.refused("already_settled", self.settle, decision, "failed", tokens=5)
        self.refused("already_settled", self.broker.alive, decision, T1)
        with self.assertRaises(sqlite3.DatabaseError):
            self.world.store.db.execute("UPDATE task_running SET settled = 0")

    def test_nothing_is_refunded(self) -> None:
        lease = self.world.lease(write=True)
        self.settle(self.world.start(lease, ceiling=ceiling(tokens=LIMITS["tokens"])))
        self.assertEqual(self.world.patch(lease, ceiling=ceiling(tokens=1)).reason, "budget_exhausted")

    def test_an_overrun_ends_the_lease(self) -> None:
        for unit in LIMITS:
            with self.subTest(unit):
                lease = self.world.lease(write=True)
                decision = self.world.start(lease, ceiling=ceiling(**{unit: 2}))
                self.assertFalse(self.settle(decision, **{unit: 3})["within_ceiling"])
                final = self.world.store.records.head("task.lease", lease)["payload"]
                self.assertEqual((final["state"], final["reason"]), ("REVOKED", "ceiling_exceeded"))

    def test_unknown_use_stays_unknown(self) -> None:
        decision = self.world.start(self.world.lease(write=True))
        done = self.broker.settle(decision, outcome="interrupted", used=None, now=T1)["payload"]
        self.assertEqual((done["used"], done["within_ceiling"]), (None, None))

    def test_a_late_result_says_that_permission_was_gone(self) -> None:
        lease = self.world.lease(write=True)
        decision = self.world.start(lease)
        self.assertEqual(self.settle(decision, now=T3_1)["permission"], "executor_stalled")
        other = self.world.start(second := self.world.lease(write=True, paths=["docs"]), paths=["docs/a.md"])
        self.world.end(second)
        self.world.store.stop("incident:1")
        self.assertEqual(self.settle(other)["permission"], "lease_ended")

    def test_only_listed_outcomes(self) -> None:
        decision = self.world.start(self.world.lease(write=True))
        self.refused("schema_violation", self.settle, decision, "merged")
        self.settle(decision)

    def test_not_inside_a_transaction(self) -> None:
        decision = self.world.start(self.world.lease(write=True))
        with self.world.store.transaction():
            self.refused("inside_transaction", self.settle, decision)
            self.refused("inside_transaction", self.broker.audit, "synthetic:task:1", T1)


class Handover(Execution):
    """Taking paths away from one agent and giving them to another."""

    def test_the_next_writer_waits_until_the_old_executor_stopped(self) -> None:
        first = self.world.lease(write=True)
        decision = self.world.start(first)
        self.assertEqual(self.world.acquire("second", write=True).reason, "writer_conflict")
        self.world.end(first)
        self.assertEqual(self.world.acquire("second", write=True, paths=["src"]).reason, "writer_draining")
        self.world.lease("second", write=True, paths=["docs"])
        self.world.lease("second")
        self.settle(decision, "cancelled")
        self.assertTrue(self.world.acquire("second", write=True).allowed)

    def test_waiting_does_not_spend_the_capability(self) -> None:
        first = self.world.lease(write=True)
        decision = self.world.start(first)
        self.world.end(first)
        proposal = self.world.proposal("second", write=True)
        crossing = self.world.crossing("second", proposal)
        self.assertEqual(self.broker.acquire(proposal, *crossing, T1).reason, "writer_draining")
        self.settle(decision, "cancelled")
        self.assertTrue(self.broker.acquire(proposal, *crossing, T1).allowed)

    def test_an_abandoned_lease_keeps_its_paths_when_it_expires(self) -> None:
        """Nobody ever reports back: the machine is gone, or only out of reach."""
        first = self.world.lease(write=True, expires_at="2030-01-01T00:04:00Z")
        decision = self.world.start(first)
        self.assertEqual(self.world.acquire("second", now=T3_1, write=True).reason, "writer_draining")
        self.assertEqual(self.world.acquire("second", now="2030-01-01T00:04:00Z", write=True).reason, "writer_draining")
        # If it comes back after all, it may not go on.
        self.refused("lease_expired", self.broker.alive, decision, "2030-01-01T00:04:00Z")

    def test_reassignment_after_a_crash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = [str(Path(directory) / name) for name in ("store", "ledger")]
            world = BrokerWorld(*paths)
            decision = world.start(first := world.lease(write=True))
            world.close()
            world = BrokerWorld(*paths)
            self.addCleanup(world.close)
            self.assertEqual(world.acquire("second", write=True, nonce="f" * 32).reason, "writer_conflict")
            world.end(first)
            self.assertEqual(world.acquire("second", write=True, nonce="e" * 32).reason, "writer_draining")
            world.broker.settle(decision, outcome="interrupted", used=None, now=T1)
            second = world.lease("second", write=True, nonce="d" * 32)
            self.assertEqual(world.patch(first, nonce="c" * 32).reason, "lease_ended")
            self.assertTrue(world.patch(second, "second", nonce="b" * 32).allowed)

    def test_conflicting_edits_after_the_base_moved(self) -> None:
        """Two writers with disjoint paths. The first result lands, so the second must start again."""
        first = self.world.lease(write=True, paths=["src/broker"])
        second = self.world.lease("second", write=True, paths=["docs"])
        self.settle(self.world.start(first))
        receipt = self.world.patch(second, "second", paths=["docs/a.md"]).receipt
        self.world.heads[REPOSITORY] = NEXT
        self.refused("stale_base", self.broker.redeem, receipt, operation="propose_patch", subject=digest("d"), now=T1)
        self.world.end(second, "second", "release")
        self.assertTrue(self.world.acquire("second", write=True, paths=["docs"], base_sha=NEXT).allowed)


class PerRun(Execution):
    LIMIT = {"memory_bytes": 1 << 30, "wall_seconds": 60}

    def lease_with(self, who: str = "writer", **changes: object) -> object:
        return self.world.acquire(who, schema_version="1.1.0", **{"per_run": self.LIMIT, **RUN, **changes})

    def test_reaches_the_executor(self) -> None:
        granted = self.lease_with()
        lease = granted.lease["envelope"]["subject"]["id"]
        receipt = self.world.act(lease, operation="run_worker", paths=[], subject=digest("d")).receipt
        grant = self.broker.redeem(receipt, operation="run_worker", subject=digest("d"), now=T1)
        self.assertEqual(grant.lease["per_run"], self.LIMIT)
        self.assertEqual(self.world.end(lease)["payload"]["per_run"], self.LIMIT)

    def test_only_for_leases_that_run_workers(self) -> None:
        self.assertEqual(
            self.lease_with(operations=["read_files"], worker_profile=None).reason, "worker_profile_mismatch"
        )
        self.refused("unknown_field", self.world.proposal, per_run=self.LIMIT, **RUN)

    def test_a_child_cannot_raise_or_drop_it(self) -> None:
        parent = self.lease_with().lease["envelope"]["subject"]["id"]
        small = {"parent": parent, "budget": {**dict.fromkeys(LIMITS, 0), "actions": 1}}
        for limits in ({**self.LIMIT, "memory_bytes": 2 << 30}, {**self.LIMIT, "wall_seconds": 61}):
            self.assertEqual(self.lease_with("second", per_run=limits, **small).reason, "exceeds_parent")
        self.assertEqual(self.world.acquire("second", **RUN, **small).reason, "exceeds_parent")
        self.assertTrue(self.lease_with("second", **small).allowed)
        # A child that runs no worker has nothing to limit.
        both = {"operations": ["run_worker", "read_files"], "worker_profile": "testing"}
        parent = self.lease_with(**both).lease["envelope"]["subject"]["id"]
        self.assertTrue(self.world.acquire("second", **{**small, "parent": parent}).allowed)


class Auditing(Execution):
    def audit(self, now: str = T1) -> dict:
        return self.broker.audit("synthetic:task:1", now)["payload"]

    def test_a_whole_task(self) -> None:
        parent = self.world.lease(write=True)
        child = self.world.lease("second", parent=parent, budget={**dict.fromkeys(LIMITS, 0), "actions": 1})
        self.world.lease("second", task="synthetic:task:2")
        self.world.patch(parent, paths=["private/secret-name.txt"])
        decision = self.world.start(parent)
        found = self.audit()
        self.assertEqual((found["status"], found["executors"]["running"]), ("task_open", 1))
        self.assertEqual([item["lease"] for item in found["leases"]], [parent, child])
        self.settle(decision)
        self.assertEqual(self.audit()["status"], "task_open")
        self.world.end(parent)
        found = self.audit()
        self.assertEqual((found["status"], found["executors"]["completed"]), ("task_ended", 1))
        self.assertEqual([item["ended_by"] for item in found["leases"]], ["cancelled_by_governance", "parent_ended"])
        self.assertIn({"operation": "propose_patch", "reason": "path_escape", "allowed": False, "count": 1}, found["decisions"])
        self.assertNotIn("secret-name", json.dumps(found))
        self.assertNotIn(digest("d"), json.dumps(found))

    def test_a_missing_receipt_shows(self) -> None:
        lease = self.world.lease(write=True)
        self.world.patch(lease)
        self.assertTrue(self.audit()["leases"][0]["accounted"])
        empty = Ledger()
        self.addCleanup(empty.close)
        restored = Broker(Gate(self.world.store, empty, self.world.authority), self.world.heads.get)
        found = restored.audit("synthetic:task:1", T1)
        self.assertEqual(found["payload"]["status"], "receipt_missing")
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_unknown_task(self) -> None:
        self.refused("unknown_task", self.broker.audit, "synthetic:task:9", T1)

    def test_an_ended_task_with_a_running_executor_is_still_open(self) -> None:
        lease = self.world.lease(write=True)
        self.world.start(lease)
        self.world.end(lease)
        self.assertEqual(self.audit()["status"], "task_open")


class Together(ContractTest):
    def test_readers_go_on_while_a_writer_works(self) -> None:
        """Real threads, each with its own connection to the same files."""
        with tempfile.TemporaryDirectory() as directory:
            paths = [str(Path(directory) / name) for name in ("store", "ledger")]
            setup = BrokerWorld(*paths)
            writer, readers = setup.lease(write=True), [setup.lease("second", paths=["."]) for _ in range(3)]
            work = [(setup.patch, writer, "writer")] + [(setup.act, lease, "second") for lease in readers]
            asked = [
                [setup.action(lease, who, **({"operation": "propose_patch", "subject": digest("d")} if lease == writer else {}))
                 for _ in range(5)] for _, lease, who in work
            ]
            setup.close()
            barrier, reasons = threading.Barrier(len(asked)), []

            def attempt(actions: list) -> None:
                world = BrokerWorld(*paths)
                barrier.wait()
                reasons.extend(world.broker.authorize(action, T1).reason for action in actions)
                world.close()

            threads = [threading.Thread(target=attempt, args=(actions,)) for actions in asked]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            after = BrokerWorld(*paths)
            self.addCleanup(after.close)
            self.assertEqual(reasons, ["within_lease"] * 20)
            self.assertTrue(all(
                item["accounted"] and item["used"]["actions"] == 5
                for item in after.broker.audit("synthetic:task:1", T1)["payload"]["leases"]
            ))

