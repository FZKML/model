"""Faster permission checks give the same answers, and keep none of them (#165)."""

import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from fzkml_common import ContractError, Record, canonical
from policy import RightsEngine
from policy.engine import MAX_BATCH
from policy.snapshot import VerifiedReader
from retrieval import Access
from retrieval_support import OPEN, SECRET, Desk, paths
from rights_reference import Reference, reason
from rights_scenario import Story, tally
from rights_support import READER, RightsWorld
from source_support import git, repository, subject
from support import ContractTest, copy, reseal
from trust_support import T1

USE = {"principal": READER, "operation": "retrieval", "now": T1}


class Watched(RightsEngine):
    """Checks at every use that a batch and the old evaluation agree with ``using``."""

    compared = 0

    def using(self, decision: Record, **use: Any) -> Any:  # type: ignore[override]
        uses = {key: use[key] for key in ("principal", "operation", "now")}
        wanted = reason(super(), decision, use["identity"], **uses)  # type: ignore[arg-type]
        old = Reference(self.store, self.ledger, self.authority)
        assert reason(old, decision, use["identity"], **uses) == wanted
        assert self.refusals([(decision, use["identity"])] * 2, **uses) == [wanted] * 2
        Watched.compared += 1
        return super().using(decision, **use)


class Parity(ContractTest):
    def tell(self, seed: int, engine: Any) -> list[Any]:
        with tempfile.TemporaryDirectory() as folder:
            story = Story(Path(folder), seed, engine)
            try:
                return story.tell(120)
            finally:
                story.world.close()

    def test_the_same_story_gives_the_same_answers(self) -> None:
        """Grants, revisions, revocations, conflicts, epochs, restarts and restores, at random."""
        seen: set[str] = set()
        for seed in range(3):
            new = self.tell(seed, Watched)
            self.assertEqual(new, self.tell(seed, Reference))
            seen |= set(tally(new))
        self.assertGreater(Watched.compared, 50)
        for expected in ("decide: rights_verified", "decide: rights_withdrawn", "decide: rights_conflicting",
                         "decide: rights_prohibited", "use: used", "use: stale_authorization"):
            self.assertIn(expected, seen)

    def test_retrieval_returns_the_same_evidence(self) -> None:
        """Through all four of its boundaries, before and after a withdrawal."""
        packs = []
        for engine in (None, Reference):
            desk = Desk()
            self.addCleanup(desk.world.close)
            if engine:
                desk.world.engine = engine(desk.world.store, desk.world.ledger, desk.world.authority)
            desk.allow(OPEN)
            access, question = desk.access(), "Where is checked_sum defined?"
            found = [desk.ask(access, question)]
            desk.withdraw(OPEN, "src/lib.rs")
            found.append(desk.ask(access, question))
            self.assertIn("src/lib.rs", paths(found[0]))
            self.assertNotIn("src/lib.rs", paths(found[1]))
            self.assertNotIn(SECRET, canonical(found).decode())
            packs.append(found)
        self.assertEqual(*packs)


class Batch(ContractTest):
    def setUp(self) -> None:
        self.open(RightsWorld())

    def open(self, world: RightsWorld) -> None:
        self.world = world
        self.addCleanup(world.close)
        repo = repository()
        world.add(repo)
        self.files = [world.add(git("blob", b"%d" % number, repo)) for number in range(4)]
        self.grants = [world.grant(file, f"grant-{number}") for number, file in enumerate(self.files)]

    def decide(self, *files: Record, **changes: Any) -> Record:
        return self.world.engine.decide(self.world.ask(*files, **changes), T1)

    def ask(self, uses: Any, **changes: Any) -> list[str | None]:
        return self.world.engine.refusals(uses, **{**USE, **changes})

    def each(self) -> list[tuple[Record, str]]:
        return [(self.decide(file), subject(file)) for file in self.files]

    def test_one_refusal_does_not_touch_the_others(self) -> None:
        uses = self.each()
        self.assertEqual(self.ask(uses), [None] * 4)
        self.world.withdraw(self.files[1], self.grants[1])
        self.world.store.revoke(self.grants[2]["envelope"]["digest"])
        self.assertEqual(self.ask(uses), [None, "rights_withdrawn", "rights_not_verified", None])

    def test_nobody_gets_the_answer_of_someone_else(self) -> None:
        shared = self.decide(self.files[0])
        other = self.decide(self.files[0], by="other")
        self.assertFalse(other["payload"]["allowed"])
        uses = [(shared, subject(self.files[0])), (other, subject(self.files[0]))]
        self.assertEqual(self.ask(uses), [None, "decision_denied"])
        self.assertEqual(self.ask(uses, principal="worker:other"), ["principal_mismatch", "decision_denied"])
        self.assertEqual(self.ask(uses[:1], operation="rag"), ["operation_mismatch"])
        self.assertEqual(self.ask([(shared, subject(self.files[1]))]), ["source_mismatch"])

    def test_purpose_and_audience_are_kept_apart(self) -> None:
        file = self.files[0]
        self.world.grant(file, "public", audience="public", purposes=["evaluation"])
        reasons = [
            self.decide(file, declared_purpose=purpose, audience=audience)["payload"]["reason"]
            for purpose in ("internal_research", "evaluation") for audience in ("organization", "public")
        ]
        self.assertEqual(reasons, ["rights_verified", "purpose_not_covered", "rights_verified", "rights_verified"])

    def test_unknown_edited_and_broken_decisions(self) -> None:
        good, name = self.decide(self.files[0]), subject(self.files[0])
        edited = copy(good)
        edited["payload"]["expires_at"] = "2030-01-01T00:10:00Z"
        reseal(edited)
        for bad in (edited, {}, {**good, "payload": {}}, self.grants[0]):
            self.assertEqual(self.ask([(bad, name), (good, name)]), ["unknown_decision", None])

    def test_the_clock_and_the_epoch(self) -> None:
        uses = self.each()
        self.assertEqual(self.ask(uses, now=uses[0][0]["payload"]["expires_at"]), ["decision_expired"] * 4)
        self.refused("malformed_timestamp", self.ask, uses, now="soon")
        self.world.store.advance_epoch(self.world.ledger, "synthetic")
        self.assertEqual(self.ask(uses), ["stale_policy_epoch"] * 4)
        self.world.store.stop("synthetic")
        self.assertEqual(self.ask(uses), ["stopped"] * 4)

    def test_access_checks_each_boundary_after_a_withdrawal(self) -> None:
        ready = self.each()
        identities = [identity for _, identity in ready]
        access = Access(self.world.engine, READER, "internal_research", "organization", [record for record, _ in ready])
        self.assertEqual(set(access.permitted("retrieval", identities, T1)), set(identities))
        self.world.withdraw(self.files[0], self.grants[0])
        # A caller's stale hints cannot short-circuit the held boundary.
        with mock.patch.object(access, "permitted", return_value=dict.fromkeys(identities, "stale")), \
                self.assertRaisesRegex(ContractError, "context_not_permitted"):
            with access.hold(("retrieval",), identities, T1):
                self.fail("withdrew one of the held sources")
        self.assertEqual(set(access.permitted("retrieval", identities, T1)), set(identities[1:]))

    def test_size_is_bounded(self) -> None:
        use = (self.decide(*self.files), subject(self.files[0]))
        self.assertEqual(self.ask([]), [])
        self.assertEqual(set(self.ask([use] * MAX_BATCH)), {None})
        self.refused("batch_too_large", self.ask, (use for _ in iter(int, 1)))  # Even if it never ends.
        with mock.patch("policy.engine.MAX_BATCH", 7):
            self.assertEqual(len(self.ask([use] * 7)), 7)
            self.refused("batch_too_large", self.ask, [use, (self.decide(*self.files, operation="rag"), "x")])
        self.assertFalse(self.world.store.db.in_transaction)

    def test_shared_reads_happen_once(self) -> None:
        uses = self.each()
        counts = []
        for call in (lambda: self.ask(uses), lambda: [reason(self.world.engine, *use, **USE) for use in uses]):
            seen: list[str] = []
            self.world.store.db.set_trace_callback(seen.append)
            call()
            self.world.store.db.set_trace_callback(None)
            counts.append(sum("SELECT body" in text for text in seen))
        self.assertLess(counts[0], counts[1])

    def test_withdrawal_from_another_connection_and_a_restart(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            files = [str(Path(folder) / name) for name in ("store", "ledger")]
            self.open(RightsWorld(*files))
            uses = self.each()
            self.assertEqual(self.ask(uses), [None] * 4)
            before = Path(folder) / "before"
            self.world.ledger.db.execute("VACUUM INTO ?", (str(before),))
            done = threading.Event()

            def withdraw() -> None:
                other = RightsWorld(*files)
                other.withdraw(self.files[0], self.grants[0])
                other.close()
                done.set()

            thread = threading.Thread(target=withdraw)
            name = subject(self.files[0])
            with self.world.engine.using(uses[0][0], identity=name, **USE):
                thread.start()
                self.assertFalse(done.wait(0.3), "a withdrawal waits for the use in progress")
                # Asked inside the lock, so the withdrawal has not happened yet.
                self.assertEqual(self.ask(uses), [None] * 4)
            thread.join(10)
            expected = ["rights_withdrawn", None, None, None]
            self.assertEqual(self.ask(uses), expected)
            self.world.close()
            for suffix in ("-wal", "-shm"):
                Path(files[1] + suffix).unlink(missing_ok=True)
            shutil.copy(before, files[1])  # An older product ledger does not bring the right back.
            world = RightsWorld(*files)
            self.addCleanup(world.close)
            self.assertEqual(world.engine.refusals(uses, **USE), expected)

    def test_a_write_inside_a_use_is_seen_by_the_next_question(self) -> None:
        uses = self.each()
        with self.world.engine.using(uses[0][0], identity=uses[0][1], **USE):
            self.world.store.mark_revoked(self.grants[1]["envelope"]["digest"])
            self.assertEqual(self.ask(uses), [None, "rights_not_verified", None, None])


class Reading(ContractTest):
    """The reader remembers which bytes were verified. It decides nothing."""

    def setUp(self) -> None:
        self.world = RightsWorld()
        self.addCleanup(self.world.close)
        self.file = self.world.source()
        self.grant = self.world.grant(self.file)
        self.engine = self.world.engine

    def decide(self) -> str:
        return str(self.engine.decide(self.world.ask(self.file), T1)["payload"]["reason"])

    def alter(self, old: str, new: str) -> None:
        db = self.world.store.db
        db.execute("DROP TRIGGER IF EXISTS records_no_update")
        db.execute("UPDATE records SET body = CAST(replace(CAST(body AS TEXT), ?, ?) AS BLOB)"
                   " WHERE kind = 'rights.grant'", (old, new))

    def test_changed_bytes_are_verified_again(self) -> None:
        allowed = self.engine.decide(self.world.ask(self.file), T1)
        for _ in range(2):  # A failure is not remembered as anything else.
            self.alter('"status":"active"', '"status":"disputed"')
            self.refused("digest_mismatch", self.decide)
            self.assertEqual(self.engine.refusals([(allowed, subject(self.file))], **USE), ["digest_mismatch"])
        self.alter('"status":"disputed"', '"status":"active"')
        self.assertEqual(self.decide(), "rights_verified")

    def test_a_returned_record_cannot_change_cached_decision_bytes(self) -> None:
        decision = self.engine.decide(self.world.ask(self.file), T1)
        use = (decision, subject(self.file))
        with self.engine.using(decision, identity=use[1], **USE) as returned:
            returned["payload"]["allowed"] = False
        self.assertEqual(self.engine.refusals([use], **USE), [None])
        self.assertGreater(self.engine._decision_reader.hits, 0)
        edited = copy(decision)
        edited["payload"]["allowed"] = 1  # Python equality is too weak for JSON values.
        self.assertEqual(self.engine.refusals([(edited, use[1])], **USE), ["unknown_decision"])

    def test_it_is_bounded_and_forgets_the_oldest_use(self) -> None:
        reader = VerifiedReader(self.world.store.records.reader)
        bodies = [canonical(self.world.grant(self.file, f"extra-{number}")) for number in range(6)]
        with mock.patch("policy.snapshot.MAX_VERIFIED", 3):
            for body in (*bodies[:3], bodies[0], bodies[3]):
                self.assertEqual(canonical(reader.load(body)), body)
            self.assertEqual(list(reader.seen), [bodies[2], bodies[0], bodies[3]])
        with mock.patch("policy.snapshot.MAX_VERIFIED_BYTES", len(bodies[0]) * 2):
            reader.load(bodies[4])
            self.assertEqual(list(reader.seen), [bodies[3], bodies[4]])
        with mock.patch("policy.snapshot.MAX_VERIFIED_BYTES", 10):
            self.assertEqual(canonical(reader.load(bodies[5])), bodies[5])  # Too large to keep, still answered.
        self.assertEqual((len(reader.seen), reader.size), (0, 0))

    def test_only_records_are_kept_between_checks(self) -> None:
        """Take every grant away behind the engine's back. Nothing it remembers can allow the request."""
        self.assertEqual(self.decide(), "rights_verified")
        self.world.store.db.execute("DROP TRIGGER records_no_delete")
        self.world.store.db.execute("DELETE FROM records WHERE kind = 'rights.grant'")
        self.assertEqual(self.decide(), "rights_unknown")

    def test_what_callers_get_is_their_own(self) -> None:
        self.decide()
        kept = self.engine._reader.seen
        self.engine.registry.require(subject(self.file))["payload"]["owner"] = "org:other"
        self.world.store.records.find("rights.grant", "identity", subject(self.file))[0]["payload"].clear()
        self.assertEqual([canonical(record) for record in kept.values()], list(kept))
        self.assertEqual(self.decide(), "rights_verified")


if __name__ == "__main__":
    unittest.main()
