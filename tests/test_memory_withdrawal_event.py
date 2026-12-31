"""Authenticate a withdrawal once, then recover from the durable governance side."""

import tempfile
from pathlib import Path

from fzkml_common import canonical, verify
from memory import Proposal
from memory.holders import Worker
from memory_support import AUTHOR, Library
from rights_support import READER
from source_support import subject
from support import ContractTest
from trust_support import T1


class WithdrawalEvent(ContractTest):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.library = Library(folder.name)
        self.addCleanup(lambda: self.library.close())
        self.source = self.library.permitted("invented-source")
        self.memory = self.library.memory
        self.key = self.library.lesson(self.source)

    def signed(self, target, by="owner"):
        return self.library.signed_by(by, "admission.withdrawal", "policy_owner", {"target": target, "reason": "rights"},
                                      "synthetic:withdraw-command")

    def read_options(self):
        return {"principal": READER, "decision": self.library.rights("retrieval", "reader", self.source), "now": T1}

    def test_interruption_after_commit_and_duplicate_replay(self):
        held = self.read_options()
        self.assertTrue(self.memory.read(self.key, **held))
        statement = self.signed(subject(self.source))
        initial = self.library.store.epoch

        def interrupted(step):
            if step == "revoked":
                raise InterruptedError(step)

        self.memory.watch = interrupted
        with self.assertRaises(InterruptedError):
            self.memory.withdraw(statement, T1)
        self.assertEqual(self.library.store.epoch, initial + 1)
        self.assertEqual(self.library.ledger.epoch, initial)
        events = list(self.library.store.records.find("admission.withdrawal_event", "target", subject(self.source)))
        self.assertEqual(len(events), 1)
        event = verify(events[0])
        self.assertEqual(event["envelope"]["inputs"][0]["digest"], statement["record"]["envelope"]["digest"])
        self.assertEqual(event["payload"]["scope"], "source")
        self.assertNotIn(b'"mac"', canonical(event))
        self.memory.close()
        self.library.memory = self.memory = self.library.open()
        self.refused("withdrawn", self.memory.read, self.key, **held)
        for _ in range(2):
            self.assertEqual(self.memory.withdraw(statement, T1), initial + 1)
        self.assertEqual(self.library.ledger.epoch, initial + 1)
        self.assertEqual(self.library.store.records.count("admission.withdrawal_event"), 1)

    def test_out_of_order_new_event_and_wrong_signer_have_no_effect(self):
        other = self.library.permitted("unrelated")
        delayed = self.signed(subject(other))
        self.memory.withdraw(self.signed(subject(self.source)), T1)
        self.refused("stale_policy_epoch", self.memory.withdraw, delayed, T1)
        self.refused("role_not_held", self.memory.withdraw, self.signed(subject(other), by="reviewer"), T1)
        self.assertFalse(self.library.engine.source_withdrawn(subject(other)))
        self.assertEqual(self.library.store.records.count("admission.withdrawal_event"), 1)

    def test_embedding_training_and_export_withdrawals_leave_memory_usable(self):
        for operation in ("embedding", "fine_tuning", "redistribution"):
            grant = self.library.grant(self.source, operation, operations=[operation])
            self.library.withdraw(self.source, grant)
        self.assertTrue(self.memory.read(self.key, **self.read_options()))
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])

    def test_retrieval_only_withdrawal_refuses_reads_and_keeps_stored_bytes(self):
        grant = self.library.grant(self.source, "retrieval-only", operations=["retrieval"])
        old = self.read_options()
        withdrew = self.library.withdraw(self.source, grant)
        self.refused("rights_withdrawn", self.memory.read, self.key, **old)
        self.assertEqual(self.memory.purge(T1)["payload"]["removed"], [])
        self.library.grant(self.source, "retrieval-only", previous=withdrew, operations=["retrieval"])
        self.assertTrue(self.memory.read(self.key, **self.read_options()))

    def test_stale_backup_and_scratch_cannot_restore_the_source(self):
        saved = self.folder / "old.bak"
        self.memory.backup(saved)
        self.memory.withdraw(self.signed(subject(self.source)), T1)
        self.assertIn(self.key, self.memory.restore(saved))
        self.refused("withdrawn", self.memory.note, AUTHOR, "invented content", [subject(self.source)])

    def test_worker_rechecks_copy_integrity_and_revocation(self):
        held = self.read_options()
        worker = Worker("synthetic-worker", self.memory)
        worker.fetch(self.key, **held)
        self.assertTrue(worker.read(self.key, **held))
        worker.copies[self.key] = b"invented wrong content marker"
        self.refused("content_mismatch", worker.read, self.key, **held)
        worker.connected = False
        self.memory.withdraw(self.signed(subject(self.source)), T1)
        self.refused("authority_unreachable", worker.read, self.key, **held)
        self.assertEqual(worker.reconnect(), 1)
        self.refused("unknown_item", worker.read, self.key, **held)

    def test_purged_derivation_cannot_return_under_its_original_key(self):
        for by_digest in (False, True):
            with self.subTest(by_digest=by_digest):
                content = b"invented cached answer by exact revocation" if by_digest else b"invented cached answer"
                key = self.memory.derive("cache", [self.key], content, T1)
                stored = self.library.ledger.head("admission.derivation", key)
                target = stored["envelope"]["digest"] if by_digest else key
                self.memory.withdraw(self.signed(target), T1)
                self.assertIn(key, self.memory.purge(T1)["payload"]["removed"])
                for _ in range(2):
                    self.refused("withdrawn", self.memory.derive, "cache", [self.key], content, T1)
                self.assertIsNone(self.memory._row(key))
                self.assertTrue(self.memory.read(self.key, **self.read_options()))

    def test_cached_model_output_cannot_serve_as_admitted_parent(self):
        key = self.memory.derive("cache", [self.key], b"invented unsupported output", T1)
        self.refused("parent_not_admitted", self.library.summarize, "A proposed summary.", (key,), self.source)
        proposal = Proposal("A generated assertion.", "arithmetic", (self.source,))
        self.refused("change_missing", self.memory.propose, proposal, author=AUTHOR,
                     decision=self.library.rights("storage", "author", self.source), now=T1)
