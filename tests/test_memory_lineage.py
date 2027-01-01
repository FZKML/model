"""A reviewer must be an outsider to every lesson in a summary, now and at every later read (#143)."""

import tempfile
from typing import Any
from unittest import mock

from memory_support import PEOPLE, READER, SECOND, Library, Registered, key_of
from support import ContractTest, digest
from trust_support import T0, T1, T2

from fzkml_common import Ledger, Record, canonical, seal, sha256
from memory import Memory, Proposal, Worker, lineage

DAY = "2030-02-01T00:00:00Z"


class LineageTest(ContractTest):
    kind: type[Library] = Registered

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lib: Any = self.kind(folder.name)
        self.addCleanup(lambda: self.lib.close())
        self.memory: Memory = self.lib.memory
        self.alpha = self.lib.permitted("alpha")

    def state(self) -> tuple[int, ...]:
        kinds = ("admission.candidate", "admission.decision", "admission.derivation", "trust.gate_decision")
        rows = self.memory.db.execute("SELECT count(*), sum(state = 'admitted') FROM items").fetchone()
        return (*(self.lib.ledger.count(kind) for kind in kinds), *rows)

    def nothing_written(self, code: str, call: Any, *arguments: Any, **options: Any) -> None:
        before = self.state()
        self.refused(code, call, *arguments, **options)
        self.assertEqual(self.state(), before)


class IndependenceTest(LineageTest):
    """``reviewer`` and ``second`` are both run by org-c. ``rights_expert`` is on nobody's side."""

    def setUp(self) -> None:
        super().setUp()
        for who in ("reviewer", "rights_expert", "colleague"):
            self.lib.appointed(who)
        self.own = self.lib.written_by("author", self.alpha, "By the author.", "reviewer")
        self.theirs = self.lib.written_by("second", self.alpha, "By the second author.", "rights_expert")

    def test_an_author_of_a_lesson_in_the_summary(self) -> None:
        summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
        for by in ("reviewer", "colleague"):  # Two accounts of the side that wrote one lesson.
            self.nothing_written("reviewer_not_independent", self.lib.admit, summary, self.alpha, by=by)
        # The author of the summary itself is refused as before.
        self.nothing_written("reviewer_not_independent", self.lib.admit, summary, self.alpha, by="same_author")
        self.lib.admit(summary, self.alpha, by="rights_expert")
        self.assertEqual(self.lib.read(key_of(summary), self.alpha), b"Both.")

    def test_an_author_two_summaries_up(self) -> None:
        first = self.lib.summarize("First.", (self.theirs,), self.alpha)
        self.lib.admit(first, self.alpha, by="rights_expert")
        top = self.lib.summarize("Second.", (key_of(first),), self.alpha)
        self.nothing_written("reviewer_not_independent", self.lib.admit, top, self.alpha, by="reviewer")
        self.lib.admit(top, self.alpha, by="rights_expert")

    def test_lessons_of_others_do_not_matter(self) -> None:
        summary = self.lib.summarize("One.", (self.own,), self.alpha)
        self.lib.admit(summary, self.alpha, by="reviewer")
        self.assertEqual(self.lib.read(key_of(summary), self.alpha), b"One.")

    def test_a_recorded_conflict_with_an_earlier_author(self) -> None:
        summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
        self.lib.register.report_conflict(self.conflict("rights_expert", SECOND), T0)
        self.nothing_written("reviewer_not_qualified", self.lib.admit, summary, self.alpha, by="rights_expert")

    def conflict(self, who: str, against: str, **changes: Any) -> Any:
        payload = {"reviewer": self.reviewer(who), "against": against, "nature": "employment", "status": "active"}
        return self.lib.tell("owner", "reviewer.conflict", "policy_owner", f"synthetic:conflict:{who}",
                             {**payload, **changes})

    def reviewer(self, who: str) -> str:
        return str(self.lib.appointment(who)["record"]["payload"]["reviewer"])

    def test_a_controller_from_before(self) -> None:
        # The reviewer was once run by the side of a lesson's author, and is now enrolled under another.
        self.lib.store.remember_controller(self.reviewer("rights_expert"), "org-c")
        with mock.patch.object(self.memory, "qualified_for", lambda *_: True):
            summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
            self.nothing_written("reviewer_not_independent", self.lib.admit, summary, self.alpha, by="rights_expert")

    def test_qualification(self) -> None:
        summary = self.lib.summarize("One.", (self.own,), self.alpha)
        self.lib.appointed("reviewer", status="revoked")
        self.nothing_written("reviewer_not_qualified", self.lib.admit, summary, self.alpha, by="reviewer")
        self.lib.register.appoint(self.lib.appointment("reviewer", ("software",)), T0)
        self.nothing_written("reviewer_not_qualified", self.lib.admit, summary, self.alpha, by="reviewer")

    def test_summary_reviewer_covers_every_ancestor_domain(self) -> None:
        def summarize(text: str, parent: str, domain: str) -> Record:
            return self.memory.propose(
                Proposal(text, domain, (), None, (parent,)),
                author=PEOPLE["author"].id, decision=self.lib.rights("storage", "author", self.alpha), now=T1,
            )

        mixed = summarize("A software summary of an arithmetic lesson.", self.own, "software")
        self.lib.register.appoint(self.lib.appointment("rights_expert", ("software",)), T0)
        self.nothing_written("reviewer_not_qualified", self.lib.admit, mixed, self.alpha, by="rights_expert")
        self.lib.register.appoint(self.lib.appointment("rights_expert", ("arithmetic", "software")), T0)
        self.lib.admit(mixed, self.alpha, by="rights_expert")
        top = summarize("An arithmetic summary of the mixed evidence.", key_of(mixed), "arithmetic")
        self.nothing_written("reviewer_not_qualified", self.lib.admit, top, self.alpha, by="reviewer")
        self.lib.admit(top, self.alpha, by="rights_expert")
        self.assertIn(b"mixed evidence", self.lib.read(key_of(top), self.alpha))
        copied = self.memory.derive("cache", [key_of(top)], b"cached", T1)
        self.lib.register.appoint(self.lib.appointment("rights_expert", ("arithmetic",)), T0)
        for key in (key_of(mixed), key_of(top), copied):
            self.refused("reviewer_not_independent", self.lib.read, key, self.alpha)
        self.assertTrue(self.lib.read(self.own, self.alpha))

    def test_an_author_nobody_enrolled(self) -> None:
        summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
        keys = self.lib.authority._keys
        with mock.patch.dict(keys):
            del keys["second"]
            self.nothing_written("unknown_principal", self.lib.admit, summary, self.alpha, by="rights_expert")

    def test_unknown_people_are_not_apart(self) -> None:
        reviewer = self.reviewer("rights_expert")
        self.assertTrue(self.memory._apart(reviewer, [SECOND]))
        self.assertFalse(self.memory._apart(reviewer, [SECOND, "worker:nobody"]))
        self.assertFalse(self.memory._apart("reviewer:nobody", [SECOND]))

    def test_refusals_name_nobody(self) -> None:
        summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
        with self.assertRaises(Exception) as caught:
            self.lib.admit(summary, self.alpha, by="reviewer")
        for word in (SECOND, PEOPLE["author"].id, "org-", "By the", "memory:"):
            self.assertNotIn(word, f"{caught.exception} {caught.exception!r} {caught.exception.__dict__}")

    # After admission

    def old(self) -> str:
        """A summary admitted when only its own author was looked at."""
        summary = self.lib.summarize("Both zebrafinch.", (self.own, self.theirs), self.alpha)
        whole = lineage.trace

        def shallow(ledger: Ledger, roots: Any, **limits: Any) -> lineage.Lineage:
            found = whole(ledger, roots, **limits)
            return lineage.Lineage(found.entries, {
                key: frozenset({entry.record["payload"]["author"]}) for key, entry in found.entries.items()
            }, found.domains)

        with mock.patch.object(lineage, "trace", shallow):
            self.lib.admit(summary, self.alpha, by="reviewer")
            self.assertTrue(self.lib.read(key_of(summary), self.alpha))
            self.copy = self.memory.derive("cache", [key_of(summary)], b"cached answer", T1)
            self.worker = Worker("worker-1", self.memory)
            self.rights = {"principal": READER, "now": T1, "decision": self.lib.rights("retrieval", "reader", self.alpha)}
            self.worker.fetch(key_of(summary), **self.rights)
        return key_of(summary)

    def assertHidden(self, key: str) -> None:
        for item in (key, self.copy):
            self.refused("reviewer_not_independent", self.lib.read, item, self.alpha)
        self.refused("reviewer_not_independent", self.worker.read, key, **self.rights)
        self.refused("reviewer_not_independent", self.memory.derive, "cache", [key], b"again", T1)
        self.refused("reviewer_not_independent", self.lib.summarize, "Above.", (key,), self.alpha)
        self.assertEqual(self.memory.unsupported(T1), [key])

    def test_a_summary_from_before_the_rule(self) -> None:
        key = self.old()
        self.assertHidden(key)
        # Kept, and readable again once somebody else reviews it.
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])
        candidate = self.lib.ledger.head("admission.candidate", key)
        self.nothing_written("reviewer_not_independent", self.lib.admit, candidate, self.alpha, by="colleague")
        second = self.lib.admit(candidate, self.alpha, by="rights_expert", until="2030-01-01T00:04:00Z")
        self.assertEqual(second["envelope"]["revision"], 2)
        for item in (key, self.copy):
            self.assertTrue(self.lib.read(item, self.alpha))
        self.assertEqual(self.memory.unsupported(T1), [])
        self.refused("already_admitted", self.lib.admit, candidate, self.alpha, by="rights_expert")

    def test_a_withdrawn_summary_needs_no_review(self) -> None:
        self.lib.withdraw_item(self.old())
        self.assertEqual(self.memory.unsupported(T1), [])

    def test_restore_and_replay_check_again(self) -> None:
        key = self.old()
        backup = self.lib.folder / "old.bak"
        self.memory.backup(backup)
        self.assertEqual(self.memory.restore(backup), [])
        self.assertHidden(key)
        self.memory.close()
        (self.lib.folder / "memory.db").write_bytes(backup.read_bytes())
        self.memory = self.lib.memory = self.lib.open()
        self.worker.memory = self.memory
        self.assertHidden(key)

    def test_what_happens_to_the_reviewer_later(self) -> None:
        summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
        key = key_of(self.lib.admit(summary, self.alpha, by="rights_expert"))
        above = self.memory._trace([key])

        def stands(now: str = DAY) -> bool:
            return self.memory._stands(above, above.entries[key], now)

        # An appointment may end, and may be renewed.
        self.assertTrue(stands("2030-12-01T00:00:00Z"))
        self.lib.appointed("rights_expert", not_before=T2)
        self.assertFalse(stands(T1))
        self.assertTrue(stands())
        self.lib.appointed("rights_expert")
        # A conflict that surfaces later was there all along.
        self.lib.register.report_conflict(self.conflict("rights_expert", SECOND), T0)
        self.refused("reviewer_not_independent", self.lib.read, key, self.alpha)
        self.lib.register.report_conflict(self.conflict("rights_expert", SECOND, status="withdrawn"), T0)
        self.assertTrue(self.lib.read(key, self.alpha))
        self.lib.appointed("rights_expert", status="revoked")
        self.refused("reviewer_not_independent", self.lib.read, key, self.alpha)
        # The lessons are judged as before.
        for item in (self.own, self.theirs):
            self.assertTrue(self.lib.read(item, self.alpha))

    def test_a_new_controller_shows_a_link(self) -> None:
        summary = self.lib.summarize("Both.", (self.own, self.theirs), self.alpha)
        key = key_of(self.lib.admit(summary, self.alpha, by="rights_expert"))
        self.lib.store.remember_controller(SECOND, "org-d")
        with mock.patch.object(self.memory, "qualified_for", lambda *_: True):
            self.refused("reviewer_not_independent", self.lib.read, key, self.alpha)


class StandingTest(LineageTest):
    """What a summary rests on has to stand when it is proposed and when it is admitted."""

    kind = Library

    def test_a_parent_withdrawn_meanwhile(self) -> None:
        key = self.lib.lesson(self.alpha)
        summary = self.lib.summarize("One.", (key,), self.alpha)
        self.lib.withdraw_item(key)
        self.nothing_written("withdrawn", self.lib.admit, summary, self.alpha)
        self.nothing_written("parent_not_admitted", self.lib.summarize, "Two.", (key,), self.alpha)
        self.nothing_written("parent_not_admitted", self.memory.derive, "cache", [key], b"x", T1)

    def test_a_parent_whose_claim_ended(self) -> None:
        claim = self.lib.claim(name="again")
        key = key_of(self.lib.admit(self.lib.propose(self.alpha, claim=claim), self.alpha))
        summary = self.lib.summarize("One.", (key,), self.alpha)
        self.lib.claim(name="again", reviewed=False, previous=claim)
        self.nothing_written("claim_superseded", self.lib.admit, summary, self.alpha)
        self.nothing_written("claim_superseded", self.lib.summarize, "Two.", (key,), self.alpha)
        self.nothing_written("claim_superseded", self.memory.derive, "cache", [key], b"x", T1)

    def test_a_parent_whose_text_is_gone_or_edited(self) -> None:
        key = self.lib.lesson(self.alpha)
        summary = self.lib.summarize("One.", (key,), self.alpha)
        self.memory.db.execute("UPDATE items SET content = ? WHERE key = ?", (b"Other.", key))
        self.nothing_written("content_mismatch", self.lib.admit, summary, self.alpha)
        self.memory.db.execute("DELETE FROM items WHERE key = ?", (key,))
        self.nothing_written("parent_missing", self.lib.admit, summary, self.alpha)

    def test_a_parent_withdrawn_after_the_gate(self) -> None:
        key = self.lib.lesson(self.alpha)
        summary = self.lib.summarize("One.", (key,), self.alpha)
        self.memory.watch = lambda step: self.lib.withdraw_item(key) if step == "crossed" else None
        self.refused("withdrawn", self.lib.admit, summary, self.alpha)
        self.assertEqual(self.lib.ledger.count("admission.decision"), 1)


class Counting(Ledger):
    """Counts reads."""

    reads = 0

    def head(self, kind: str, subject: str) -> Record | None:
        self.reads += 1
        return super().head(kind, subject)

    def get(self, digest: str) -> Record | None:
        self.reads += 1
        return super().get(digest)


class TraceTest(ContractTest):
    """The walk itself, on records put straight into a ledger."""

    def setUp(self) -> None:
        self.ledger = Counting()
        self.addCleanup(self.ledger.close)
        self.made = 0

    def store(self, kind: str, key: str, payload: dict[str, Any]) -> Record:
        record = seal(kind=kind, subject_id=key, payload=payload, purpose="evidence",
                      actor={"id": "synthetic:keeper", "role": "keeper"}, policy_epoch=0, created_at=T0)
        self.ledger.append(record)
        return record

    def item(self, *parents: str, key: str | None = None, admitted: bool = True, author: str = "worker:one",
             domain: str = "arithmetic",
             decision: dict[str, Any] | None = None) -> str:
        self.made += 1
        body = {
            "schema_version": "1.0.0", "author": author, "domain": domain,
            "content_digest": sha256(str(self.made).encode()), "sources": [], "parents": sorted(parents),
            "change": None, "claim": None, "regression": None,
        }
        key = key or f"memory:item:{sha256(canonical(body))[7:]}"
        candidate = self.store("admission.candidate", key, body)
        if admitted:
            self.store("admission.decision", key, {**{
                "schema_version": "1.0.0", "candidate": candidate["envelope"]["digest"],
                "content_digest": body["content_digest"], "author": author, "sources": [], "claim": None,
                "parents": body["parents"], "reviewer": "reviewer:one", "review": digest("1"), "rights": digest("2"),
            }, **(decision or {})})
        return key

    def walk(self, *keys: str, **limits: int) -> lineage.Lineage:
        return lineage.trace(self.ledger, keys, **limits)

    def test_ancestors_come_first_and_authors_add_up(self) -> None:
        a, b = self.item(author="worker:a", domain="privacy"), self.item(author="worker:b")
        left, right = self.item(a, b, author="worker:c"), self.item(b, author="worker:d", domain="software")
        top = self.item(left, right, author="worker:c")
        found = self.walk(top)
        order = list(found.entries)
        self.assertEqual((len(order), order[-1]), (5, top))
        for key, entry in found.entries.items():
            for parent in entry.parents:
                self.assertLess(order.index(parent), order.index(key))
        self.assertEqual(found.authors[top], {"worker:a", "worker:b", "worker:c", "worker:d"})
        self.assertEqual(found.authors[right], {"worker:b", "worker:d"})
        self.assertEqual(found.domains[top], {"arithmetic", "privacy", "software"})
        self.assertEqual(found.domains[right], {"arithmetic", "software"})
        self.assertEqual(self.walk(left, right, left).authors.keys(), {a, b, left, right})

    def test_every_item_is_looked_up_once(self) -> None:
        # Each level names both items of the level below, so there are 2 to the power of 20 paths.
        counts = {}
        level = (self.item(), self.item())
        for depth in range(1, 21):
            level = (self.item(*level), self.item(*level))
            if depth in (10, 20):
                self.ledger.reads = 0
                self.assertEqual(len(self.walk(*level).entries), 2 * (depth + 1))
                counts[depth] = self.ledger.reads
        self.assertEqual(counts, {10: 2 * 22, 20: 2 * 42})

    def test_limits(self) -> None:
        chain = [self.item()]
        for _ in range(4):
            chain.append(self.item(chain[-1]))
        self.assertEqual(len(self.walk(chain[4], depth=5, records=5).entries), 5)
        self.refused("lineage_too_deep", self.walk, chain[4], depth=4)
        self.refused("lineage_too_large", self.walk, chain[4], records=4)
        # A short way to an item does not hide a long one.
        self.refused("lineage_too_deep", self.walk, self.item(chain[0], chain[4]), depth=5)
        self.refused("lineage_too_deep", self.walk, chain[0], chain[4], depth=4)
        wide = [self.item() for _ in range(9)]
        self.ledger.reads = 0
        self.refused("lineage_too_large", self.walk, *wide, records=3)
        self.assertLessEqual(self.ledger.reads, 6)
        self.assertEqual(len(self.walk(chain[4]).entries), 5)

    def test_cycles(self) -> None:
        one, two, three = (f"memory:item:{n * 64}" for n in "123")
        self.item(two, key=one)
        self.item(three, key=two)
        self.item(one, key=three)
        for key in (one, two, three):
            self.refused("lineage_cycle", self.walk, key)
        self.item("memory:item:" + "4" * 64, key="memory:item:" + "4" * 64)
        self.refused("lineage_cycle", self.walk, "memory:item:" + "4" * 64)
        self.refused("lineage_cycle", self.walk, self.item(one))

    def test_forged_records(self) -> None:
        self.refused("unknown_item", self.walk, "memory:item:" + "0" * 64)
        self.refused("unknown_item", self.walk, self.item("memory:item:" + "0" * 64))
        self.refused("lineage_mismatch", self.walk, self.item(key="memory:item:" + "5" * 64))
        a = self.item()
        for changes in ({"author": "worker:other"}, {"parents": []}, {"content_digest": digest("0")},
                        {"claim": digest("0")},
                        {"sources": [{"identity": "source:git:" + "0" * 64, "revision": "1", "artifact_digest": digest("0")}]}):
            forged = self.item(a, decision=changes)
            self.refused("lineage_mismatch", self.walk, forged)
            self.refused("lineage_mismatch", self.walk, self.item(forged))
        self.refused("unknown_item", self.walk, self.item(decision={"candidate": digest("9")}))
        other = self.ledger.head("admission.candidate", a)
        assert other is not None
        self.refused("lineage_mismatch", self.walk, self.item(decision={"candidate": other["envelope"]["digest"]}))

    def test_a_decision_on_something_that_is_not_its_candidate(self) -> None:
        a = self.item()
        source = self.ledger.head("admission.decision", a)
        assert source is not None
        # A sound decision, copied to another key.
        self.store("admission.decision", "memory:item:" + "7" * 64, source["payload"])
        self.refused("lineage_mismatch", self.walk, "memory:item:" + "7" * 64)
        # The right content under another name.
        body = {"schema_version": "1.0.0", "author": "worker:one", "domain": "arithmetic", "content_digest": digest("4"),
                "sources": [], "parents": [a], "change": None, "claim": None, "regression": None}
        key = f"memory:item:{sha256(canonical(body))[7:]}"
        misnamed = self.store("admission.candidate", "memory:item:" + "6" * 64, body)
        self.store("admission.decision", key, {
            **source["payload"], "parents": [a], "content_digest": digest("4"), "candidate": misnamed["envelope"]["digest"]})
        self.refused("lineage_mismatch", self.walk, key)
        # A decision in place of a candidate. It has the same fields, but nobody proposed it.
        posing = f"memory:item:{sha256(canonical(source['payload']))[7:]}"
        stand_in = self.store("admission.decision", posing, source["payload"])
        self.store_next("admission.decision", posing, {**source["payload"], "candidate": stand_in["envelope"]["digest"]}, stand_in)
        self.refused("lineage_mismatch", self.walk, posing)

    def store_next(self, kind: str, key: str, payload: dict[str, Any], previous: Record) -> None:
        self.ledger.append(seal(
            kind=kind, subject_id=key, payload=payload, purpose="evidence", policy_epoch=0, created_at=T0,
            actor={"id": "synthetic:keeper", "role": "keeper"}, previous=previous))

    def test_a_parent_that_was_never_admitted(self) -> None:
        waiting = self.item(admitted=False)
        self.assertFalse(self.walk(waiting).entries[waiting].admitted)
        self.refused("parent_not_admitted", self.walk, self.item(waiting))

    def test_copies(self) -> None:
        item = self.item(author="worker:a")
        body = {"schema_version": "1.0.0", "kind": "cache", "parents": [item], "sources": [], "content_digest": digest("3")}
        key = f"memory:derived:{sha256(canonical(body))[7:]}"
        self.store("admission.derivation", key, body)
        self.assertEqual(self.walk(key).authors[key], {"worker:a"})
        false = "memory:derived:" + "0" * 64
        self.store("admission.derivation", false, body)
        self.refused("lineage_mismatch", self.walk, false)


class LimitTest(LineageTest):
    kind = Library

    def test_limits_hold_before_anything_is_written(self) -> None:
        with mock.patch.object(lineage, "MAX_DEPTH", 3):
            key = self.lib.lesson(self.alpha)
            for level in range(2):
                key = key_of(self.lib.admit(self.lib.summarize(f"Level {level}.", (key,), self.alpha), self.alpha))
            self.assertTrue(self.lib.read(key, self.alpha))
            self.nothing_written("lineage_too_deep", self.lib.summarize, "Too far.", (key,), self.alpha)
            self.nothing_written("lineage_too_deep", self.memory.derive, "cache", [key], b"x", T1)
        with mock.patch.object(lineage, "MAX_RECORDS", 3):
            self.nothing_written("lineage_too_large", self.lib.summarize, "Too many.", (key,), self.alpha)
        with mock.patch.object(lineage, "MAX_RECORDS", 2):
            self.refused("lineage_too_large", self.lib.read, key, self.alpha)
            # Forgetting has no limit, and too much lineage is no reason to delete.
            self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])
            self.lib.withdraw_item(key)
            self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [key])
