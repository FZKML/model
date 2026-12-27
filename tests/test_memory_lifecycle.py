"""Lessons that contradict, replace or outlive each other, and what an interruption leaves (#18)."""

import os
import signal
import subprocess
import sys
import tempfile
from typing import Any
from unittest import mock

from memory_support import AFTER, AUTHOR, BEFORE, READER, Library, key_of, receipt
from source_support import artifact, subject
from support import ContractTest, copy, digest, reseal
from trust_support import T0, T1

from fzkml_common import ContractError, Ledger, canonical
from fzkml_common.schema import ROOT
from memory import Memory, Worker
from memory.store import _Look

CANARY = "zebrafinch-canary-7731"


class Shelf(ContractTest):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lib = Library(folder.name)
        self.addCleanup(lambda: self.lib.close())
        self.alpha, self.beta = self.lib.permitted("alpha"), self.lib.permitted("beta")

    @property
    def memory(self) -> Memory:
        return self.lib.memory

    def restart(self) -> None:
        self.lib.close()
        self.lib = Library(str(self.lib.folder))

    def summary(self, text: str, *parents: str) -> str:
        both = (self.alpha, self.beta)
        return key_of(self.lib.admit(self.lib.summarize(text, parents, *both), *both))

    def read(self, key: str) -> bytes:
        return self.lib.read(key, self.alpha, self.beta)


class DisputeTest(Shelf):
    def setUp(self) -> None:
        super().setUp()
        self.one = self.lib.lesson(self.alpha, text="Always check the sum.")
        self.other = self.lib.lesson(self.beta, text="Never check the sum.")
        self.above = self.summary("On sums.", self.one)
        self.cached = self.memory.derive("cache", [self.above], b"cached answer", T1)

    def assertDisputed(self, *keys: str) -> None:
        for key in keys:
            self.refused("lesson_disputed", self.read, key)

    def test_neither_side_is_read_nor_anything_above(self) -> None:
        apart = self.lib.lesson(self.beta, text="On something else.")
        worker = Worker("worker-1", self.memory)
        rights: dict[str, Any] = {
            "principal": READER, "now": T1, "decision": self.lib.rights("retrieval", "reader", self.alpha, self.beta)}
        worker.fetch(self.one, **rights)
        waiting = self.lib.summarize("Both.", (self.one, self.other), self.alpha, self.beta)
        record = self.memory.dispute(self.one, self.other, T1)
        self.assertEqual(self.memory.dispute(self.other, self.one, T1), record)
        self.assertDisputed(self.one, self.other, self.above, self.cached)
        self.refused("lesson_disputed", worker.read, self.one, **rights)
        self.refused("lesson_disputed", self.lib.admit, waiting, self.alpha, self.beta)
        self.refused("lesson_disputed", self.lib.summarize, "Again.", (self.one,), self.alpha)
        self.refused("lesson_disputed", self.memory.derive, "cache", [self.other], b"x", T1)
        self.assertTrue(self.read(apart))
        # It is a question, so nothing is deleted.
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])

    def test_withdrawing_the_wrong_side_settles_it(self) -> None:
        self.memory.dispute(self.one, self.other, T1)
        self.lib.withdraw_item(self.other)
        for key in (self.one, self.above, self.cached):
            self.assertTrue(self.read(key))
        self.refused("withdrawn", self.read, self.other)

    def test_withdrawing_the_dispute(self) -> None:
        first = self.memory.dispute(self.one, self.other, T1)
        self.lib.withdraw_item(first["envelope"]["digest"])
        self.assertTrue(self.read(self.above))
        self.assertTrue(self.read(self.other))
        again = self.memory.dispute(self.one, self.other, T1)
        self.assertEqual(again["envelope"]["revision"], 2)
        self.assertDisputed(self.one, self.other)

    def test_a_restored_product_ledger_does_not_end_it(self) -> None:
        old = (self.lib.folder / "ledger.db").read_bytes()
        self.memory.dispute(self.one, self.other, T1)
        self.lib.close()
        (self.lib.folder / "ledger.db").write_bytes(old)
        self.lib = Library(str(self.lib.folder))
        self.assertDisputed(self.one, self.other)

    def test_what_can_be_disputed(self) -> None:
        candidate = key_of(self.lib.propose(self.alpha, text="Not admitted."))
        self.refused("nothing_to_dispute", self.memory.dispute, self.one, self.one, T1)
        for bad in (candidate, self.cached, "memory:item:" + "0" * 64):
            self.refused("not_admitted", self.memory.dispute, self.one, bad, T1)
        with self.lib.store.transaction():
            self.refused("inside_transaction", self.memory.dispute, self.one, self.other, T1)


class ReplacedTest(Shelf):
    """An architectural decision was replaced, or a source turned out wrong."""

    def setUp(self) -> None:
        super().setUp()
        self.old = self.lib.lesson(self.alpha, text="Use one global lock.")
        self.kept = self.lib.lesson(self.beta, text="Take locks in one order.")
        self.above = self.summary("Locks: one global lock, one order.", self.old, self.kept)

    def test_a_replaced_decision_takes_its_summary_with_it(self) -> None:
        self.assertEqual(self.memory.survivors(self.above, T1), sorted([self.old, self.kept]))
        new = self.lib.lesson(self.alpha, text="Use a lock for each shard.")
        self.lib.withdraw_item(self.old)
        for key in (self.old, self.above):
            self.refused("withdrawn", self.read, key)
        self.assertEqual(self.memory.survivors(self.above, T1), [self.kept])
        # Also after the text is gone.
        self.memory.purge(T1)
        self.assertEqual(self.memory.survivors(self.above, T1), [self.kept])
        # The old words cannot come back on the lessons that are left.
        self.refused("withdrawn", self.lib.summarize, "Locks: one global lock, one order.", (self.kept,), self.beta)
        self.refused("withdrawn", self.lib.summarize, "Locks: one global lock, one order.", (self.kept, new),
                     self.alpha, self.beta)
        rebuilt = self.lib.summarize("Locks: one for each shard, one order.", (self.kept, new), self.alpha, self.beta)
        self.refused("not_admitted", self.read, key_of(rebuilt))  # A new text needs a new review.
        self.lib.admit(rebuilt, self.alpha, self.beta)
        self.assertTrue(self.read(key_of(rebuilt)))

    def test_survivors_can_be_read_now(self) -> None:
        self.lib.look(**{"src/sum.rs": "9" * 40})
        self.assertEqual(self.memory.survivors(self.above, T1), [])
        self.lib.look()
        self.memory.dispute(self.old, self.kept, T1)
        self.assertEqual(self.memory.survivors(self.above, T1), [])
        self.refused("unknown_item", self.memory.survivors, "memory:item:" + "0" * 64, T1)

    def test_the_same_words_without_the_withdrawn_source(self) -> None:
        both = self.lib.lesson(self.alpha, self.beta, text="From two papers.")
        self.assertTrue(self.read(both))
        self.assertTrue(self.lib.propose(self.beta, text="From two papers."))  # Nothing is wrong with it yet.
        self.lib.withdraw_item(subject(self.alpha))
        self.refused("withdrawn", self.lib.propose, self.beta, text="From two papers.",
                     claim=self.lib.claim(name="other"))
        self.assertTrue(self.lib.propose(self.beta, text="From one paper."))

    def test_the_same_words_of_a_withdrawn_lesson_under_a_new_claim(self) -> None:
        self.lib.withdraw_item(self.old)
        self.refused("withdrawn", self.lib.propose, self.alpha, text="Use one global lock.",
                     claim=self.lib.claim(name="other"))
        waiting = self.lib.propose(self.beta, text="A bad idea.")
        self.lib.withdraw_item(waiting["envelope"]["digest"])
        self.refused("withdrawn", self.lib.propose, self.beta, text="A bad idea.", claim=self.lib.claim(name="third"))

    def test_the_same_words_under_a_renewed_claim(self) -> None:
        claim = self.lib.claim(name="again")
        key = key_of(self.lib.admit(self.lib.propose(self.alpha, text="Kept.", claim=claim), self.alpha))
        above = self.summary("Above.", key)
        renewed = self.lib.claim(name="again", previous=claim, limitations=["Synthetic, second look."])
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], sorted([key, above]))
        again = key_of(self.lib.admit(self.lib.propose(self.alpha, text="Kept.", claim=renewed), self.alpha))
        self.assertTrue(self.read(again))
        self.assertTrue(self.read(self.summary("Above.", again)))

    def test_evidence_that_is_withdrawn_after_it_was_accepted(self) -> None:
        for named in ("review", "claim", "candidate"):
            with self.subTest(named):
                key = self.lib.lesson(self.alpha, text=f"Rests on a {named}.")
                above = self.summary(f"Above {named}.", key)
                decision = self.lib.ledger.head("admission.decision", key)
                assert decision is not None
                self.lib.withdraw_item(decision["payload"][named])
                for item in (key, above):
                    self.refused("withdrawn", self.read, item)

    def test_a_rejected_repair_never_becomes_a_lesson(self) -> None:
        # The change was undone, so the branch holds the blob from before it.
        candidate = self.lib.propose(self.alpha, text="From a rejected repair.")
        self.lib.look(**{"src/sum.rs": "c" * 40})
        self.refused("change_not_in_place", self.lib.admit, candidate, self.alpha, look=False)
        self.refused("change_not_in_place", self.lib.admit,
                     self.lib.summarize("Above.", (self.old,), self.alpha), self.alpha, look=False)
        self.assertEqual(self.lib.ledger.head("admission.decision", key_of(candidate)), None)


class SourceTest(Shelf):
    def test_contradicting_reports_about_a_source(self) -> None:
        key = self.lib.lesson(self.alpha)
        above = self.summary("Above.", key)
        # The same published revision now has other bytes.
        self.lib.add(artifact(b"other bytes", name="alpha", policy_epoch=self.lib.store.epoch))
        for item in (key, above):
            with self.assertRaises(ContractError) as caught:
                self.read(item)
            self.assertIn(caught.exception.code, ("decision_denied", "rights_conflicting"))
        self.assertTrue(self.lib.read(self.lib.lesson(self.beta, text="Not touched."), self.beta))
        # Blocked, not gone: the report may be the wrong one.
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])

    def test_a_right_for_one_purpose_serves_no_other(self) -> None:
        key = self.lib.lesson(self.alpha)
        for operation in ("storage", "training", "redistribution"):
            decision = self.lib.rights(operation, "reader", self.alpha)
            with self.assertRaises(ContractError) as caught:
                self.memory.read(key, principal=READER, decision=decision, now=T1)
            self.assertIn(caught.exception.code, ("decision_denied", "operation_mismatch"))
        self.assertTrue(self.read(key))


class HostileTest(Shelf):
    """Forged, replayed and expired evidence. A refusal repeats nothing it was given."""

    def refusal(self, call: Any, *arguments: Any, **options: Any) -> str:
        before = self.lib.ledger.count("admission.decision")
        with self.assertRaises(ContractError) as caught:
            call(*arguments, **options)
        error = caught.exception
        shown = f"{error} {error!r} {error.__dict__} {error.__cause__}"
        for word in (CANARY, subject(self.alpha), "alpha", AUTHOR):
            self.assertNotIn(word, shown)
        self.assertEqual(self.lib.ledger.count("admission.decision"), before)
        return error.code

    def test_malformed_and_forged_candidates(self) -> None:
        candidate = self.lib.propose(self.alpha, text=f"Lesson {CANARY}.")
        broken = copy(candidate)
        broken["payload"]["author"] = CANARY
        extra = copy(candidate)
        extra["payload"][CANARY] = CANARY
        later = copy(candidate)
        later["payload"]["domain"] = "governance"
        for record, code in (
            ({}, "schema_violation"), ({"envelope": CANARY}, "schema_violation"), (broken, "digest_mismatch"),
            (reseal(extra), "unknown_field"), (reseal(later), "unknown_candidate"),
        ):
            if code in ("schema_violation",):
                self.assertEqual(self.refusal(self.memory.admit, record, review=None, request=None, capability=None,
                                              decision=candidate, now=T1), code)
            else:
                self.assertEqual(self.refusal(self.lib.admit, record, self.alpha), code)

    def test_replayed_and_expired_grants(self) -> None:
        first, second = (self.lib.propose(self.alpha, text=f"Lesson {CANARY} {n}.") for n in "12")
        used: dict[str, Any] = {}
        admit = self.memory.admit
        with mock.patch.object(self.memory, "admit", lambda item, **options: (used.update(options), admit(item, **options))[1]):
            self.lib.admit(first, self.alpha)
        self.assertEqual(self.refusal(self.memory.admit, first, **used), "already_admitted")
        self.assertEqual(self.refusal(self.memory.admit, second, **used), "review_mismatch")
        review = self.lib.review(action="admit_memory", expires_at=T0, resource={
            "id": key_of(second), "digest": second["envelope"]["digest"]})
        self.assertEqual(self.refusal(self.lib.admit, second, self.alpha, review=review), "review_expired")
        self.assertEqual(self.refusal(self.lib.admit, second, self.alpha, until="2030-01-01T00:00:30Z"), "admission_denied")
        old = self.lib.rights("storage", "keeper", self.alpha)
        self.assertEqual(self.refusal(self.lib.admit, second, self.alpha, decision=old, now="2030-01-01T00:17:00Z"),
                         "reviewer_not_qualified")
        with mock.patch.object(self.memory, "qualified_for", lambda *_: True):
            self.assertEqual(self.refusal(self.lib.admit, second, self.alpha, decision=old, now="2030-01-01T00:17:00Z"),
                             "decision_expired")
        # A review from before the policy changed.
        reviewed: dict[str, Any] = {}
        with mock.patch.object(self.memory, "admit", lambda item, **options: reviewed.update(options)):
            self.lib.admit(second, self.alpha)
        self.lib.withdraw_item(digest("0"))
        self.assertEqual(self.refusal(self.memory.admit, second, **reviewed), "stale_policy_epoch")

    def test_forged_references(self) -> None:
        for proposal, code in (
            ({"claim": reseal({**copy(receipt(BEFORE, 1))})}, "claim_not_accepted"),
            ({"regression": (receipt(AFTER, 0), receipt(BEFORE, 1))}, "regression_mismatch"),
        ):
            self.assertEqual(self.refusal(self.lib.propose, self.alpha, text=CANARY, **proposal), code)
        claim = copy(self.lib.claim(name="real"))
        claim["envelope"]["subject"]["id"] = "claim:forged"
        self.assertEqual(self.refusal(self.lib.propose, self.alpha, text=CANARY, claim=reseal(claim)), "claim_superseded")
        unknown = artifact(b"never registered", name="gamma")
        self.assertEqual(self.refusal(self.lib.propose, unknown, text=CANARY,
                                      decision=self.lib.rights("storage", "author", self.alpha)), "unknown_identity")

    def test_no_text_in_any_record_or_in_the_two_ledgers(self) -> None:
        key = self.lib.lesson(self.alpha, text=f"Lesson {CANARY}.")
        self.memory.derive("cache", [key], CANARY.encode(), T1)
        with self.assertRaises(ContractError):
            self.lib.propose(self.alpha, text=f"{CANARY} ghp_" + "a" * 24)
        self.lib.withdraw_item(key)
        receipt_ = self.memory.purge(T1)
        self.assertNotIn(CANARY.encode(), canonical(receipt_))
        for name in ("ledger.db", "governance.db", "memory.db"):
            self.assertNotIn(CANARY.encode(), (self.lib.folder / name).read_bytes(), name)

    def test_source_names_stay_out_of_memory_records(self) -> None:
        named = self.lib.permitted(CANARY)
        key = self.lib.lesson(named, text="Lesson.")
        self.memory.derive("cache", [key], b"x", T1)
        for kind in ("admission.candidate", "admission.decision", "admission.derivation"):
            for record in self.lib.ledger.history(kind):
                self.assertNotIn(CANARY.encode(), canonical(record))


# Runs in a process of its own, which kills itself at the chosen moment.
_VICTIM = """
import os, signal, sys
from unittest import mock
import offline
offline.install()
from fzkml_common import Ledger
from memory import Memory
from memory_support import Library
from source_support import subject
from trust_support import T1

def die(*_, **__):
    os.kill(os.getpid(), signal.SIGKILL)

where, folder, key, source = sys.argv[1:]
lib = Library(folder)
alpha = lib.store.records.head("source.identity", source)
append = Ledger.append
def after(kind):
    def stop(self, record):
        done = append(self, record)
        if record["envelope"]["kind"] == kind:
            die()
        return done
    return mock.patch.object(Ledger, "append", stop)

if where == "propose":
    claim, rights = lib.claim(name="new"), lib.rights("storage", "author", alpha)
    with after("admission.candidate"):
        lib.propose(alpha, text="Interrupted.", claim=claim, decision=rights)
elif where == "text":
    put = Memory._put
    claim, rights = lib.claim(name="new"), lib.rights("storage", "author", alpha)
    with mock.patch.object(Memory, "_put", lambda *a: (put(*a), die())):
        lib.propose(alpha, text="Interrupted.", claim=claim, decision=rights)
elif where == "admit":
    with after("admission.decision"):
        lib.admit(lib.ledger.head("admission.candidate", key), alpha)
elif where == "crossed":
    lib.memory.watch = lambda step: die() if step == "crossed" else None
    lib.admit(lib.ledger.head("admission.candidate", key), alpha)
elif where == "derive":
    with after("admission.derivation"):
        lib.memory.derive("cache", [key], b"zebrafinch cached", T1)
elif where == "withdraw":
    lib.memory.watch = lambda step: die() if step == "revoked" else None
    lib.withdraw_item(key)
elif where == "purge":
    lib.memory.watch = lambda step: die() if step == "delete" else None
    lib.memory.purge(T1)
elif where == "restore":
    lib.memory.watch = lambda step: die() if step == "restoring" else None
    lib.memory.restore(lib.folder / "old.bak")
"""


class KilledTest(Shelf):
    def kill(self, where: str, key: str = "") -> None:
        self.lib.close()
        paths = os.pathsep.join(str(ROOT / name) for name in ("src", "tests", "tools"))
        done = subprocess.run(
            [sys.executable, "-c", _VICTIM, where, str(self.lib.folder), key, subject(self.alpha)],
            env={**os.environ, "PYTHONPATH": paths}, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.lib = Library(str(self.lib.folder))

    def rows(self) -> int:
        return int(self.memory.db.execute("SELECT count(*) FROM items").fetchone()[0])

    def test_a_proposal_is_recorded_whole_or_not(self) -> None:
        for where, rows in (("propose", 0), ("text", 1)):
            self.kill(where)
            self.assertEqual((self.lib.ledger.count("admission.candidate"), self.rows()), (0, rows))
            # A text that no record names belongs to nobody.
            self.assertEqual(len(self.memory.purge(T1)["payload"]["removed"]), rows)
        claim = self.lib.ledger.history("claim.decision")[-1]
        record = self.lib.propose(self.alpha, text="Interrupted.", claim=claim)
        self.lib.admit(record, self.alpha)
        self.assertEqual(self.lib.read(key_of(record), self.alpha), b"Interrupted.")

    def test_an_admission_is_whole_or_absent(self) -> None:
        candidate = self.lib.propose(self.alpha)
        key = key_of(candidate)
        self.kill("crossed", key)
        self.refused("not_admitted", self.lib.read, key, self.alpha)
        # The capability is spent, so another one is needed.
        self.refused("admission_denied", self.lib.admit, candidate, self.alpha)
        self.lib.admit(candidate, self.alpha, until="2030-01-01T00:04:00Z")
        self.assertTrue(self.lib.read(key, self.alpha))
        other = self.lib.propose(self.alpha, text="Other.")
        self.kill("admit", key_of(other))
        # Written, but the transaction around it never ended.
        self.assertIsNone(self.lib.ledger.head("admission.decision", key_of(other)))
        self.refused("not_admitted", self.lib.read, key_of(other), self.alpha)

    def test_removal_continues(self) -> None:
        key = self.lib.lesson(self.alpha)
        above = key_of(self.lib.admit(self.lib.summarize("Above.", (key,), self.alpha), self.alpha))
        self.memory.backup(self.lib.folder / "old.bak")
        self.kill("withdraw", key)
        for step in ("purge", "restore"):
            for item in (key, above):
                with self.assertRaises(ContractError):
                    self.lib.read(item, self.alpha)
            self.kill(step)
        self.assertFalse((self.lib.folder / "memory.db.restoring").exists())
        self.assertTrue(self.memory.purge(T1)["payload"]["complete"])
        self.assertEqual(self.rows(), 0)

    def test_a_copy_without_its_bytes(self) -> None:
        key = self.lib.lesson(self.alpha)
        self.kill("derive", key)
        found = self.lib.ledger.history("admission.derivation")[0]
        self.refused("unknown_item", self.lib.read, key_of(found), self.alpha)
        again = self.memory.derive("cache", [key], b"zebrafinch cached", T1)
        self.assertEqual(again, key_of(found))
        self.assertEqual(self.lib.read(again, self.alpha), b"zebrafinch cached")


class CostTest(Shelf):
    def reads_of_a_purge(self, copies: int) -> int:
        key = self.lib.lesson(self.alpha, text=f"With {copies} copies.")
        keys = [self.memory.derive("cache", [key], str(n).encode(), T1) for n in range(copies)]
        self.summary(f"Above {copies}.", key)
        calls = [0]
        get, head = Ledger.get, Ledger.head

        def count(call: Any) -> Any:
            def counted(*arguments: Any) -> Any:
                calls[0] += 1
                return call(*arguments)
            return counted

        with mock.patch.object(Ledger, "get", count(get)), mock.patch.object(Ledger, "head", count(head)):
            self.memory.purge(T1)
        self.lib.withdraw_item(key)
        self.assertLessEqual(set(keys), set(self.memory.purge(T1)["payload"]["removed"]))
        return calls[0]

    def test_a_purge_reads_each_item_once(self) -> None:
        few, many = self.reads_of_a_purge(2), self.reads_of_a_purge(12)
        self.assertLessEqual(many - few, 10 * 2)  # Up to two kinds are tried for each copy.

    def test_a_look_is_not_kept(self) -> None:
        key = self.lib.lesson(self.alpha)
        look = _Look(self.memory)
        self.assertFalse(look(key))
        self.lib.withdraw_item(key)
        self.assertFalse(look(key))
        self.assertTrue(_Look(self.memory, look.known)(key))
        self.assertTrue(self.memory.dead(key))

    def test_a_withdrawal_while_a_holder_cleans_up(self) -> None:
        key = self.lib.lesson(self.alpha)
        case = self

        class Slow:
            name = "slow"

            def purge(self, dead: Any) -> int:
                case.assertFalse(dead(key))
                case.lib.withdraw_item(key)
                return 0

            def residual(self, dead: Any) -> int:
                return int(dead(key))

        self.memory.holders.append(Slow())
        payload = self.memory.purge(T1)["payload"]
        self.assertEqual((payload["complete"], payload["holders"][0]["state"]), (False, "copies_remain"))

    def test_a_withdrawal_during_a_purge_is_seen_by_its_second_look(self) -> None:
        first, second = (self.lib.lesson(self.alpha, text=text) for text in ("First.", "Second."))
        self.lib.withdraw_item(first)

        def watch(step: str) -> None:
            if step == "delete":
                self.memory.watch = lambda step: None
                self.lib.withdraw_item(second)

        self.memory.watch = watch
        self.assertEqual(self.memory.purge(T1)["payload"], {
            "schema_version": "1.0.0", "removed": [first], "residual": 1, "holders": [], "complete": False})
        self.assertTrue(self.memory.purge(T1)["payload"]["complete"])
