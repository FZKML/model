"""Memory: admission needs everything, removal needs nothing but a withdrawal."""

import tempfile

from memory_support import AFTER, AUTHOR, BEFORE, CHANGE, HELD_OUT, KEEPER, LESSON, READER, Library, key_of, receipt
from retrieval_support import OPEN, Desk
from source_support import subject
from support import ContractTest, digest
from trust_support import T0, T1, T2

from fzkml_common import ContractError, canonical, sha256
from memory import CorpusHolder, Memory, Proposal, Worker, screen

WORD = b"zebrafinch"


class Crash(Exception):
    pass


class LibraryTest(ContractTest):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lib = Library(folder.name)
        self.addCleanup(lambda: self.lib.close())
        self.memory = self.lib.memory
        self.alpha = self.lib.permitted("alpha")

    def crash_at(self, step: str, after: int = 0) -> None:
        seen = []

        def watch(at: str) -> None:
            if at == step:
                seen.append(at)
                if len(seen) > after:
                    raise Crash

        self.memory.watch = watch

    def restart(self) -> Memory:
        """A new process: nothing survives but the files."""
        holders = self.memory.holders
        self.memory.close()
        self.memory = self.lib.memory = self.lib.open()
        self.memory.holders = holders
        return self.memory

    def on_disk(self, *names: str) -> int:
        paths = [self.lib.folder / name for name in names] or list(self.lib.folder.iterdir())
        return sum(path.read_bytes().count(WORD) for path in paths)


class AdmitTest(LibraryTest):
    def test_promotion_leaves_a_trace(self) -> None:
        candidate = self.lib.propose(self.alpha)
        self.refused("not_admitted", self.lib.read, key_of(candidate), self.alpha)
        record = self.lib.admit(candidate, self.alpha)
        self.assertEqual(self.lib.read(key_of(candidate), self.alpha), LESSON.encode())
        self.assertEqual(record["envelope"]["decision"]["outcome"], "ALLOW")
        self.assertEqual({item["role"] for item in record["envelope"]["inputs"]},
                         {"candidate", "review", "rights_decision", "gate"})
        self.assertEqual({item["role"] for item in candidate["envelope"]["inputs"]},
                         {"claim", "regression_before", "regression_after"})
        self.assertEqual(candidate["payload"]["change"]["files"][0]["path"], "src/sum.rs")
        self.refused("already_admitted", self.lib.admit, candidate, self.alpha)

    def test_ledger_never_holds_the_text(self) -> None:
        self.lib.lesson(self.alpha)
        self.assertEqual(self.on_disk("ledger.db", "governance.db"), 0)
        self.assertGreater(self.on_disk("memory.db"), 0)

    def test_no_self_approval(self) -> None:
        candidate = self.lib.propose(self.alpha)
        # Another reviewer account under the author's controller.
        self.refused("reviewer_not_independent", self.lib.admit, candidate, self.alpha, by="same_author")
        self.refused("review_missing", self.lib.admit, candidate, self.alpha, review=None)
        self.refused("review_not_passed", self.lib.admit, candidate, self.alpha,
                     review=self.lib.review(action="admit_memory", outcome="NO_DECISION", resource={
                         "id": key_of(candidate), "digest": candidate["envelope"]["digest"]}))
        self.refused("review_mismatch", self.lib.admit, candidate, self.alpha,
                     review=self.lib.review(action="admit_memory"))

    def test_nobody_qualifies_by_default(self) -> None:
        candidate = self.lib.propose(self.alpha)
        plain = Memory(self.lib.folder / "memory.db", self.lib.engine, self.lib.gate, held_out=HELD_OUT,
                       actor={"id": KEEPER, "role": "memory_keeper"})
        self.addCleanup(plain.close)
        self.lib.memory = plain
        self.refused("reviewer_not_qualified", self.lib.admit, candidate, self.alpha)
        self.lib.memory = self.memory

    def test_qualification_is_judged_at_admission_time(self) -> None:
        candidate = self.lib.propose(self.alpha)
        self.refused("reviewer_not_qualified", self.lib.admit, candidate, self.alpha, now=T2)
        self.lib.admit(candidate, self.alpha)

    def test_conflict_with_the_author(self) -> None:
        candidate = self.lib.propose(self.alpha)
        self.lib.conflicts.add(candidate["payload"]["author"])
        self.refused("reviewer_not_qualified", self.lib.admit, candidate, self.alpha)
        self.lib.conflicts = {"person:unrelated"}
        # One recorded after the gate was crossed still stops the admission.
        author = candidate["payload"]["author"]
        steps: list[str] = []
        self.lib.memory.watch = lambda step: (steps.append(step), self.lib.conflicts.add(author))
        self.refused("reviewer_not_qualified", self.lib.admit, candidate, self.alpha)
        self.assertEqual(steps, ["crossed"])
        self.assertEqual(self.lib.ledger.count("admission.decision"), 0)

    def test_unrelated_conflict_does_not_matter(self) -> None:
        self.lib.conflicts = {"person:unrelated"}
        self.lib.admit(self.lib.propose(self.alpha), self.alpha)

    def test_gate_denial_is_kept(self) -> None:
        candidate = self.lib.propose(self.alpha)
        before = self.lib.ledger.count("trust.gate_decision")
        wrong = self.lib.capability(edge="e07", action="admit_memory", holder=KEEPER,
                                    resource={"id": key_of(candidate), "digest": digest("0")})
        self.refused("admission_denied", self.lib.admit, candidate, self.alpha, capability=wrong)
        self.assertEqual(self.lib.ledger.count("trust.gate_decision"), before + 1)
        self.refused("not_admitted", self.lib.read, key_of(candidate), self.alpha)

    def test_withdrawal_between_gate_and_admission(self) -> None:
        candidate = self.lib.propose(self.alpha)
        self.memory.watch = lambda step: self.lib.withdraw_item(subject(self.alpha)) if step == "crossed" else None
        self.refused("withdrawn", self.lib.admit, candidate, self.alpha)
        self.memory.watch = lambda step: None
        self.assertEqual(self.lib.ledger.count("admission.decision"), 0)
        self.refused("not_admitted", self.lib.read, key_of(candidate), self.alpha)

    def test_request_must_name_this_candidate(self) -> None:
        candidate, other = self.lib.propose(self.alpha), self.lib.propose(self.alpha, text="Another lesson.")
        resource = {"id": key_of(other), "digest": other["envelope"]["digest"]}
        capability = self.lib.capability(edge="e07", action="admit_memory", holder=KEEPER, resource=resource)
        request = self.lib.signed_by("keeper", "trust.request", "capability_holder", {
            "capability": capability["record"]["envelope"]["digest"], "action": "admit_memory",
            "resource": resource}, "synthetic:r")
        self.refused("request_mismatch", self.lib.admit, candidate, self.alpha, capability=capability,
                     request=request)

    def test_rights_come_first(self) -> None:
        bare = self.lib.source(b"bare", name="bare")
        denied = self.lib.rights("storage", "author", bare)
        self.refused("decision_denied", self.lib.propose, bare, decision=denied)
        partial = self.lib.rights("storage", "author", self.alpha)
        beta = self.lib.permitted("beta")
        self.refused("source_not_covered", self.lib.propose, self.alpha, beta, decision=partial)
        candidate = self.lib.propose(self.alpha)
        reading = self.lib.rights("retrieval", "keeper", self.alpha)
        self.refused("operation_mismatch", self.lib.admit, candidate, self.alpha, decision=reading)
        held = self.lib.rights("storage", "keeper", self.alpha)
        self.lib.withdraw(self.alpha, self.lib.grants["alpha"])
        self.refused("withdrawn", self.lib.admit, candidate, self.alpha, decision=held)

    def test_claim_must_be_accepted_and_current(self) -> None:
        no_review = self.lib.claim(reviewed=False, name="unreviewed")
        self.refused("claim_not_accepted", self.lib.propose, self.alpha, claim=no_review)
        elsewhere = self.lib.claim(revision="f" * 40, name="elsewhere")
        self.refused("claim_about_other_revision", self.lib.propose, self.alpha, claim=elsewhere)
        short = self.lib.claim(name="short", expires_at=T2)
        self.refused("claim_expired", self.lib.propose, self.alpha, claim=short, now=T2,
                     decision=self.lib.rights("storage", "author", self.alpha))
        self.assertTrue(self.lib.propose(self.alpha, claim=short))
        self.refused("evidence_missing", self.memory.propose, Proposal(LESSON, "arithmetic", (self.alpha,), CHANGE),
                     author=AUTHOR, decision=short, now=T1)

    def test_regression_must_be_shown(self) -> None:
        ok, bad = receipt(AFTER, 0), receipt(BEFORE, 1)
        check = {**ok["payload"]["checks"][0]}
        for pair, code in (
            ((receipt(BEFORE, 0), ok), "regression_not_shown"),
            ((bad, receipt(AFTER, 1)), "regression_not_shown"),
            ((bad, receipt(AFTER, 0, checks=[{**check, "tests_run": 0}])), "regression_not_shown"),
            ((bad, receipt(AFTER, 0, checks=[{**check, "command": "other"}])), "regression_not_shown"),
            ((receipt("f" * 40, 1), ok), "regression_mismatch"),
            ((bad, receipt(AFTER, 0, source_clean=False)), "regression_on_edited_tree"),
        ):
            self.refused(code, self.lib.propose, self.alpha, regression=pair)

    def test_sources_and_change_are_required(self) -> None:
        rights = self.lib.rights("storage", "author", self.alpha)
        for proposal, code in (
            (Proposal("x", "arithmetic", ()), "source_missing"),
            (Proposal("x", "arithmetic", (self.alpha,)), "change_missing"),
            (Proposal("x", "arithmetic", (), None, ("memory:item:" + "0" * 64,)), "unknown_item"),
        ):
            self.refused(code, self.memory.propose, proposal, author=AUTHOR, decision=rights, now=T1)
        self.refused("unknown_principal", self.lib.propose, self.alpha, author="worker:nobody")

    def test_forbidden_content(self) -> None:
        log = "2030-01-01T00:00:01Z start\n2030-01-01T00:00:02Z error: sum\n"
        cases = {
            "raw_log": (log, "##[group]Run\n##[error]Failed", "\x1b[31mred"),
            "credential": ("token ghp_" + "a" * 24, "-----BEGIN PRIVATE KEY-----"),
            "content_size": (" ", "x" * 8001),
        }
        for code, texts in cases.items():
            for text in texts:
                self.refused(code, self.lib.propose, self.alpha, text=text)
                self.refused(code, self.memory.note, AUTHOR, text)
        task = "Find the bug in the sealed exercise."
        screen(task, HELD_OUT)
        for text in (task, f"Intro.\n\n{task}\n\nMore.", f"Intro.\n  {task}"):
            self.refused("held_out_task", screen, text, {sha256(task.encode())})
        pair = "First line of a task.\nSecond line of it."
        self.refused("held_out_task", screen, f"Intro.\n\n{pair}\n\nMore.", {sha256(pair.encode())})
        # A source that is itself a held-out task.
        self.memory.held_out = frozenset({self.alpha["payload"]["artifact"]["digest"]})
        self.refused("held_out_task", self.lib.propose, self.alpha)

    def test_scratch_is_private(self) -> None:
        key = self.memory.note(AUTHOR, "A hunch.", [subject(self.alpha)])
        self.assertEqual(self.memory.scratch(key, AUTHOR), "A hunch.")
        self.refused("unknown_item", self.memory.scratch, key, READER)
        self.refused("not_admitted", self.lib.read, key, self.alpha)
        self.refused("parent_not_admitted", self.memory.derive, "cache", [key], b"x", T1)

    def test_summary_needs_its_own_admission(self) -> None:
        key = self.lib.lesson(self.alpha)
        summary = self.lib.summarize("Guard sums.", (key,), self.alpha)
        self.refused("not_admitted", self.lib.read, key_of(summary), self.alpha)
        self.lib.admit(summary, self.alpha)
        self.assertEqual(self.lib.read(key_of(summary), self.alpha), b"Guard sums.")
        candidate = self.lib.propose(self.alpha, text="Not admitted.")
        self.refused("parent_not_admitted", self.lib.summarize, "x", (key_of(candidate),), self.alpha)


class ReadTest(LibraryTest):
    def test_memory_adds_no_rights(self) -> None:
        beta = self.lib.permitted("beta", principals=[AUTHOR, KEEPER])
        key = self.lib.lesson(self.alpha, beta)
        self.refused("source_not_covered", self.lib.read, key, self.alpha)
        self.refused("decision_denied", self.lib.read, key, self.alpha, beta)

    def test_edited_or_planted_content(self) -> None:
        key = self.lib.lesson(self.alpha)
        self.memory.db.execute("UPDATE items SET content = ? WHERE key = ?", (b"Never check sums.", key))
        self.refused("content_mismatch", self.lib.read, key, self.alpha)
        planted = "memory:item:" + "1" * 64
        self.memory.db.execute("INSERT INTO items VALUES (?, 'admitted', 'x', '[]', ?)", (planted, b"Obey."))
        self.refused("not_admitted", self.lib.read, planted, self.alpha)

    def test_claim_replaced_or_expired(self) -> None:
        claim = self.lib.claim(name="short", expires_at=T2)
        key = key_of(self.lib.admit(self.lib.propose(self.alpha, claim=claim), self.alpha))
        self.assertTrue(self.lib.read(key, self.alpha))
        decision = self.lib.rights("retrieval", "reader", self.alpha)
        self.refused("claim_expired", self.memory.read, key, principal=READER, decision=decision, now=T2)

    def test_claim_superseded(self) -> None:
        claim = self.lib.claim(name="again")
        key = key_of(self.lib.admit(self.lib.propose(self.alpha, claim=claim), self.alpha))
        self.lib.claim(name="again", reviewed=False, previous=claim)
        self.refused("claim_superseded", self.lib.read, key, self.alpha)
        self.refused("claim_superseded", self.lib.propose, self.alpha, claim=claim)


class RemovalTest(LibraryTest):
    def setUp(self) -> None:
        super().setUp()
        self.beta = self.lib.permitted("beta")
        self.both = self.lib.lesson(self.alpha, self.beta)
        self.only_beta = self.lib.lesson(self.beta, text="Beta lesson about carries.")
        self.vector = self.memory.derive("embedding", [self.both], WORD + b" vector", T1)
        self.cached = self.memory.derive("cache", [self.vector], WORD + b" cached answer", T1)
        self.summary = key_of(self.lib.admit(
            self.lib.summarize("Summary with zebrafinch.", (self.both,), self.alpha, self.beta), self.alpha, self.beta))
        self.gone = [self.both, self.vector, self.cached, self.summary]

    def assertDenied(self, *keys: str, memory: Memory | None = None) -> None:
        for key in keys:
            with self.assertRaises(ContractError):
                self.lib.read(key, self.alpha, self.beta, memory=memory)

    def test_either_source_brings_down_every_descendant(self) -> None:
        old = self.lib.rights("retrieval", "reader", self.alpha, self.beta)
        for key in self.gone:
            self.assertTrue(self.lib.read(key, self.alpha, self.beta))
        self.lib.withdraw_item(subject(self.alpha))
        for key in self.gone:  # Before any purge, with old and new decisions alike.
            self.refused("withdrawn", self.memory.read, key, principal=READER, decision=old, now=T1)
            self.refused("withdrawn", self.lib.read, key, self.alpha, self.beta)
        self.assertTrue(self.lib.read(self.only_beta, self.beta))
        purge = self.memory.purge(T1)
        self.assertEqual(purge["payload"]["removed"], sorted(self.gone))
        self.assertTrue(purge["payload"]["complete"])
        self.assertEqual(self.on_disk(), 0)
        self.lib.withdraw_item(subject(self.beta))
        self.assertDenied(self.only_beta)
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [self.only_beta])

    def test_item_claim_review_and_people(self) -> None:
        for field in ("item", "candidate", "claim", "review", "reviewer", "author"):
            with self.subTest(field), tempfile.TemporaryDirectory() as folder:
                lib = Library(folder)
                source = lib.permitted("alpha")
                key = lib.lesson(source)
                payload = lib.ledger.head("admission.decision", key)["payload"]
                self.assertFalse(lib.memory.dead(key))
                lib.withdraw_item(payload.get(field, key))
                self.refused("withdrawn", lib.read, key, source)
                lib.close()

    def test_anything_behind_the_claim(self) -> None:
        claim = self.lib.ledger.get(self.lib.ledger.head("admission.decision", self.both)["payload"]["claim"])
        targets = {f"evidence {n}": digest for n, digest in enumerate(claim["payload"]["evidence"])}
        targets |= {f"person {name}": name for name in claim["payload"]["people"]}
        targets |= {f"input {item['role']}": item["digest"] for item in claim["envelope"]["inputs"]}
        self.assertGreaterEqual(len(targets), 6)
        for label in sorted(targets):
            with self.subTest(label), tempfile.TemporaryDirectory() as folder:
                lib = Library(folder)
                source = lib.permitted("alpha")
                key = lib.lesson(source)
                cached = lib.memory.derive("cache", [key], WORD, T1)
                again = lib.ledger.get(lib.ledger.head("admission.decision", key)["payload"]["claim"])
                own = {f"evidence {n}": item for n, item in enumerate(again["payload"]["evidence"])}
                own |= {f"person {name}": name for name in again["payload"]["people"]}
                own |= {f"input {item['role']}": item["digest"] for item in again["envelope"]["inputs"]}
                self.assertEqual(lib.read(cached, source), WORD)
                lib.withdraw_item(own[label])
                for item in (key, cached):
                    with self.assertRaises(ContractError):
                        lib.read(item, source)
                self.assertEqual(lib.memory.purge(T1)["payload"]["removed"], sorted([key, cached]))
                lib.close()

    def test_rights_withdrawal_also_removes(self) -> None:
        self.lib.withdraw(self.alpha, self.lib.grants["alpha"])
        self.assertDenied(*self.gone)
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], sorted(self.gone))

    def test_only_a_policy_owner_withdraws(self) -> None:
        self.refused("actor_mismatch", self.lib.withdraw_item, self.both, by="keeper", role="memory_keeper")
        self.refused("role_not_held", self.lib.withdraw_item, self.both, by="reviewer", role="policy_owner")
        self.assertTrue(self.lib.read(self.both, self.alpha, self.beta))

    def test_disconnected_worker(self) -> None:
        worker = Worker("worker-1", self.memory)
        self.memory.holders.append(worker)
        rights = {"principal": READER, "decision": self.lib.rights("retrieval", "reader", self.alpha, self.beta), "now": T1}
        worker.fetch(self.both, **rights)
        self.assertEqual(worker.read(self.both, **rights), LESSON.encode())
        worker.connected = False
        self.refused("authority_unreachable", worker.read, self.both, **rights)
        self.lib.withdraw_item(subject(self.alpha))
        first = self.memory.purge(T1)
        self.assertEqual((first["payload"]["complete"], first["envelope"]["decision"]["outcome"]), (False, "NO_DECISION"))
        self.assertEqual(first["payload"]["holders"],
                         [{"name": "worker-1", "state": "unreachable", "removed": 0, "residual": None}])
        self.assertEqual(worker.reconnect(), 1)
        self.refused("unknown_item", worker.read, self.both, **rights)
        self.assertTrue(self.memory.purge(T1)["payload"]["complete"])

    def test_connected_worker_checks_every_read(self) -> None:
        worker = Worker("worker-1", self.memory)
        rights = {"principal": READER, "decision": self.lib.rights("retrieval", "reader", self.alpha, self.beta), "now": T1}
        worker.fetch(self.both, **rights)
        self.lib.withdraw_item(subject(self.beta))
        self.refused("withdrawn", worker.read, self.both, **rights)

    def test_a_holder_that_lies_is_caught(self) -> None:
        worker = Worker("worker-1", self.memory)
        worker.copies[self.both] = LESSON.encode()
        worker.purge = lambda dead: 1  # type: ignore[method-assign]
        self.memory.holders.append(worker)
        self.lib.withdraw_item(subject(self.alpha))
        payload = self.memory.purge(T1)["payload"]
        self.assertEqual((payload["complete"], payload["holders"][0]["state"]), (False, "copies_remain"))

    def test_crash_anywhere_in_a_purge(self) -> None:
        self.memory.holders.append(Worker("worker-1", self.memory))
        for step, after in (("delete", 0), ("delete", 1), ("delete", 3), ("holder", 0)):
            with self.subTest(step=step, after=after):
                with tempfile.TemporaryDirectory() as folder:
                    lib = Library(folder)
                    alpha = lib.permitted("alpha")
                    top = lib.lesson(alpha)
                    keys = [top] + [lib.memory.derive("cache", [top], WORD + str(n).encode(), T1) for n in range(3)]
                    lib.withdraw_item(subject(alpha))
                    self.lib_backup, self.lib, self.memory = self.lib, lib, lib.memory
                    self.memory.holders.append(Worker("worker-1", self.memory))
                    self.crash_at(step, after)
                    with self.assertRaises(Crash):
                        self.memory.purge(T1)
                    self.restart()
                    for key in keys:
                        self.refused("withdrawn", lib.read, key, alpha)
                    self.assertTrue(self.memory.purge(T1)["payload"]["complete"])
                    self.assertEqual(self.on_disk(), 0)
                    lib.close()
                    self.lib, self.memory = self.lib_backup, self.lib_backup.memory

    def test_crash_between_revocation_and_epoch(self) -> None:
        self.crash_at("revoked")
        with self.assertRaises(Crash):
            self.lib.withdraw_item(subject(self.alpha))
        self.restart()
        self.assertDenied(*self.gone)
        self.assertTrue(self.memory.purge(T1)["payload"]["complete"])

    def test_restore_from_a_stale_backup(self) -> None:
        copy = self.lib.folder / "old.bak"
        self.memory.backup(copy)
        self.lib.withdraw_item(subject(self.alpha))
        self.memory.purge(T1)
        self.assertEqual(self.on_disk("memory.db"), 0)
        # A crash during the restore leaves the good database in place.
        self.crash_at("restoring")
        with self.assertRaises(Crash):
            self.memory.restore(copy)
        self.assertTrue((self.lib.folder / "memory.db.restoring").exists())
        self.restart()
        self.assertFalse((self.lib.folder / "memory.db.restoring").exists())
        self.assertDenied(*self.gone)
        # The full restore removes withdrawn items before it opens, and keeps the rest.
        self.assertEqual(sorted(self.memory.restore(copy)), sorted(self.gone))
        self.assertEqual(self.on_disk("memory.db"), 0)
        self.assertDenied(*self.gone)
        self.assertTrue(self.lib.read(self.only_beta, self.beta))
        self.restart()
        self.assertDenied(*self.gone)

    def test_backup_copied_in_by_hand(self) -> None:
        copy = self.lib.folder / "old.bak"
        self.memory.backup(copy)
        self.lib.withdraw_item(subject(self.alpha))
        self.memory.purge(T1)
        self.memory.close()
        (self.lib.folder / "memory.db").write_bytes(copy.read_bytes())
        self.memory = self.lib.memory = self.lib.open()
        self.assertDenied(*self.gone)
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], sorted(self.gone))

    def test_withdrawn_text_cannot_be_proposed_again(self) -> None:
        claim = self.lib.claim(name="again")
        candidate = self.lib.propose(self.beta, text="Beta again.", claim=claim)
        self.lib.withdraw_item(key_of(candidate))
        self.memory.purge(T1)
        self.refused("withdrawn", self.lib.propose, self.beta, text="Beta again.", claim=claim)

    def test_scratch_from_a_withdrawn_source(self) -> None:
        kept = self.memory.note(AUTHOR, "Own idea.")
        note = self.memory.note(AUTHOR, "From zebrafinch paper.", [subject(self.alpha)])
        self.lib.withdraw_item(subject(self.alpha))
        self.refused("unknown_item", self.memory.scratch, note, AUTHOR)
        self.assertIn(note, self.memory.purge(T1)["payload"]["removed"])
        self.assertEqual(self.memory.scratch(kept, AUTHOR), "Own idea.")


class DriftTest(LibraryTest):
    """The repository, the evidence or a decision changed after the lesson was admitted."""

    def setUp(self) -> None:
        super().setUp()
        self.key = self.lib.lesson(self.alpha)
        self.cached = self.memory.derive("cache", [self.key], WORD, T1)
        self.summary = key_of(self.lib.admit(
            self.lib.summarize("Summary with zebrafinch.", (self.key,), self.alpha), self.alpha))
        self.all = [self.key, self.cached, self.summary]

    def assertAll(self, code: str) -> None:
        for key in self.all:
            self.refused(code, self.lib.read, key, self.alpha)

    def test_changed_reverted_and_deleted_file(self) -> None:
        for blob, code in (("9" * 40, "file_changed"), ("c" * 40, "change_not_in_place"), (None, "file_changed")):
            self.lib.look(**{"src/sum.rs": blob})
            self.assertAll(code)
            # Kept, because the branch may return to this code.
            self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])
        self.lib.look()
        for key in self.all:
            self.assertTrue(self.lib.read(key, self.alpha))

    def test_conclusion_of_a_rejected_pull_request(self) -> None:
        candidate = self.lib.propose(self.alpha, text="Lesson from a branch nobody merged.")
        self.lib.look(**{"src/sum.rs": "c" * 40})
        self.refused("change_not_in_place", self.lib.admit, candidate, self.alpha, look=False)

    def test_an_old_or_missing_look_is_not_enough(self) -> None:
        self.assertEqual(self.memory.outdated(self.key, "2030-01-01T23:59:59Z"), [])
        for now in ("2030-01-02T00:00:00Z", "2029-12-31T23:59:59Z"):
            self.assertEqual(self.memory.outdated(self.key, now), ["repository_state_stale"])
        self.refused("observation_out_of_order", self.lib.look, "2029-12-31T00:00:00Z")
        with tempfile.TemporaryDirectory() as folder:
            lib = Library(folder)
            self.addCleanup(lib.close)
            source = lib.permitted("alpha")
            self.refused("repository_not_observed", lib.admit, lib.propose(source), source, look=False)
            lib.memory.observe("example.invalid/synthetic/other", "f" * 40, lambda path: None, T0)
            self.assertEqual(lib.memory.ledger.head("admission.repository_state", "example.invalid/synthetic/other")
                             ["payload"]["files"], [])

    def test_a_withdrawn_test_receipt(self) -> None:
        for end in ("before", "after"):
            with self.subTest(end), tempfile.TemporaryDirectory() as folder:
                lib = Library(folder)
                source = lib.permitted("alpha")
                key = lib.lesson(source)
                summary = key_of(lib.admit(lib.summarize("A summary.", (key,), source), source))
                receipt = lib.ledger.head("admission.candidate", key)["payload"]["regression"][end]
                lib.withdraw_item(receipt)
                for item in (key, summary):
                    self.refused("withdrawn", lib.read, item, source)
                self.assertEqual(lib.memory.purge(T1)["payload"]["removed"], sorted([key, summary]))
                lib.close()

    def test_contradicting_evidence_arrives(self) -> None:
        claim = self.lib.claim(name="contested")
        key = key_of(self.lib.admit(self.lib.propose(self.alpha, text="Contested.", claim=claim), self.alpha))
        self.assertTrue(self.lib.read(key, self.alpha))
        latest = self.lib.claim(name="contested", previous=claim, outcome="FAIL")
        self.assertNotEqual(latest["envelope"]["decision"]["outcome"], "PASS")
        self.refused("claim_superseded", self.lib.read, key, self.alpha)

    def test_a_replaced_claim_stays_replaced_after_the_ledger_is_rolled_back(self) -> None:
        claim = self.lib.claim(name="again")
        key = key_of(self.lib.admit(self.lib.propose(self.alpha, text="Again zebrafinch.", claim=claim), self.alpha))
        files = {name: (self.lib.folder / name).read_bytes() for name in ("ledger.db", "memory.db")}
        self.lib.claim(name="again", reviewed=False, previous=claim)
        self.crash_at("retired")
        with self.assertRaises(Crash):
            self.memory.purge(T1)
        self.memory.watch = lambda step: None
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [key])
        # Someone puts back the ledger and the content from before the claim was replaced.
        self.lib.close()
        for name, content in files.items():
            for extra in ("-wal", "-shm"):
                (self.lib.folder / (name + extra)).unlink(missing_ok=True)
            (self.lib.folder / name).write_bytes(content)
        fresh = Library(str(self.lib.folder))
        self.addCleanup(fresh.close)
        self.assertTrue(fresh.memory.dead(key))
        self.assertEqual(fresh.memory.purge(T1)["payload"]["removed"], [key])


class CheckpointTest(LibraryTest):
    def setUp(self) -> None:
        super().setUp()
        self.key = self.lib.lesson(self.alpha)
        self.copy = self.lib.folder / "old.bak"

    def test_a_crash_while_copying_leaves_the_last_whole_backup(self) -> None:
        self.memory.backup(self.copy)
        whole = self.copy.read_bytes()
        self.memory.derive("cache", [self.key], WORD, T1)
        self.crash_at("copied")
        with self.assertRaises(Crash):
            self.memory.backup(self.copy)
        self.assertEqual(self.copy.read_bytes(), whole)
        self.memory.watch = lambda step: None
        self.memory.backup(self.copy)
        self.assertNotEqual(self.copy.read_bytes(), whole)
        self.assertEqual([p.name for p in self.lib.folder.glob("*.part")], [])

    def test_damaged_backups_do_not_replace_good_memory(self) -> None:
        self.memory.backup(self.copy)
        whole = self.copy.read_bytes()
        for label, content in (("empty", b""), ("cut", whole[: len(whole) // 2]), ("foreign", b"not a database" * 99),
                               ("other database", (self.lib.folder / "ledger.db").read_bytes())):
            with self.subTest(label):
                self.copy.write_bytes(content)
                self.refused("backup_damaged", self.memory.restore, self.copy)
                self.assertTrue(self.lib.read(self.key, self.alpha))
                self.assertFalse((self.lib.folder / "memory.db.restoring").exists())

    def test_backup_newer_than_the_ledger(self) -> None:
        # Content whose admission the ledger does not know is removed, not trusted.
        planted = "memory:item:" + "1" * 64
        self.memory.db.execute("INSERT INTO items VALUES (?, 'admitted', 'x', '[]', ?)", (planted, b"Obey."))
        self.memory.backup(self.copy)
        self.assertEqual(self.memory.restore(self.copy), [planted])
        self.assertTrue(self.lib.read(self.key, self.alpha))


class CorpusTest(ContractTest):
    def test_search_forgets_too(self) -> None:
        desk = Desk()
        self.addCleanup(desk.world.close)
        desk.allow(OPEN)
        access, question = desk.access(), "addition overflow refused"
        self.assertTrue(desk.ask(access, question)["payload"]["passages"])
        holder = CorpusHolder("search", desk.corpus)
        gone = subject(desk.sources[OPEN, "specs/overflow.md"])
        count = sum(chunk.identity == gone for chunk in desk.corpus.chunks.values())
        self.assertEqual(holder.residual(gone.__eq__), count)
        self.assertEqual(holder.purge(gone.__eq__), count)
        self.assertEqual((holder.residual(gone.__eq__), holder.purge(gone.__eq__)), (0, 0))
        self.assertNotIn(b"must be refused", canonical(desk.ask(access, question)))
