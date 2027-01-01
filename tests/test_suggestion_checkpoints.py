"""Approved synthetic edits survive a restart without replaying inference or execution."""

import os
import tempfile
from pathlib import Path
from unittest import mock

from broker_support import AGENTS, REPOSITORY
from gateway import Reply
from gateway_support import SECRET
from support import ContractTest, digest
from task_pipeline import Suggestion, SuggestionCheckpoints
from task_pipeline.suggesting import SUGGESTION
from test_task_proposals import snapshot
from test_task_suggestions import FILES, REPAIR, SuggestingWorld

EXPIRES = "2030-01-01T00:02:00Z"
AFTER = "2030-01-01T00:02:01Z"
CANARY = "private_synthetic_completion_canary"


class Checkpoints(ContractTest):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.world = self.open_world(asking=True)
        self.request, self.result = self.world.ask(Reply(self.world.identity, "tool_calls", CANARY, (REPAIR,), 3, 1))
        self.suggestion = self.world.suggesting.take(self.request, self.result)
        self.work = self.world.work(self.suggestion)
        self.release = self.work.release()
        self.permit = self.approval()
        self.handle = self.permit["record"]["envelope"]["digest"]
        self.checkpoints = self.open_checkpoints()
        self.original = snapshot(self.world.source)

    def open_world(self, *, asking=False):
        world = SuggestingWorld(str(self.directory / "gov.db"), str(self.directory / "inference.db"),
                                str(self.directory), asking=asking, files=FILES)
        self.addCleanup(world.close)
        return world

    def open_checkpoints(self, **options):
        return SuggestionCheckpoints(self.world.suggesting, self.directory / "checkpoints", **options)

    def restart(self):
        saved = self.world.time, self.world.serial, self.world.documents
        self.world.close()
        self.world = self.open_world()
        self.world.time, self.world.serial, self.world.documents = saved
        self.work.world = self.world
        self.checkpoints = self.open_checkpoints()

    def approval(self, **changes):
        note = self.suggestion.record
        return self.world.speak(
            "owner", "pipeline.checkpoint_permit", {
                "scope": "retain_synthetic_edit", "suggestion": note["envelope"]["digest"],
                "request": self.request["envelope"]["digest"], "response": self.result.record["payload"]["response_digest"],
                "edit": note["payload"]["edit"], "plan": self.work.plan["envelope"]["digest"],
                "lease": self.work.lease, "principal": AGENTS["writer"].id, "task": self.suggestion.task,
                "repository": note["payload"]["repository"], "base_sha": note["payload"]["base_sha"],
                "expires_at": EXPIRES, **changes,
            }, role="policy_owner", outcome="PASS",
        )

    def save(self, *, approval=None, suggestion=None, release=None):
        return self.checkpoints.save(
            suggestion or self.suggestion, self.request, self.work.plan, approval or self.permit, release or self.release,
        )

    def resume(self):
        return self.checkpoints.resume(self.handle, self.request, self.permit, self.release, 237, self.work.show)

    def assert_private(self):
        for path in (self.directory / "checkpoints").iterdir():
            data = path.read_bytes()
            self.assertNotIn(CANARY.encode(), data)
            self.assertNotIn(SECRET.encode(), data)
        for ledger in (self.world.ledger, self.world.store.records):
            for (record,) in ledger.db.execute("SELECT body FROM records"):
                self.assertNotIn(CANARY.encode(), record)
                self.assertNotIn(SECRET.encode(), record)

    def test_explicit_custody_resumes_once_with_a_different_process_state(self):
        self.assertEqual(list((self.directory / "checkpoints").glob("*.edit")), [])
        self.assertEqual(self.save(), self.handle)
        self.assertEqual(self.save(), self.handle)
        self.assert_private()
        self.world.end(self.suggestion.record["payload"]["asked_under"], who="writer", action="release", now=self.world.time)
        before = self.world.ledger.count("inference.attempt"), self.world.ledger.count("inference.receipt")
        self.restart()
        with mock.patch.object(self.world, "ask", side_effect=AssertionError("unexpected inference")):
            done = self.resume()
            self.refused("suggestion_used", self.resume)
        self.assertTrue(done.proposed.succeeded)
        self.assertEqual(done.record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(before, (self.world.ledger.count("inference.attempt"), self.world.ledger.count("inference.receipt")))
        self.assertEqual(self.checkpoints.sweep()["purged"], 1)
        self.assertEqual(self.checkpoints.sweep()["purged"], 0)
        self.assertEqual(snapshot(self.world.source), self.original)
        self.assertEqual(self.world.left_over(), [])
        self.assert_private()

    def test_bad_scope_principal_or_content_leaves_no_bytes(self):
        for key, wrong in (
            ("response", digest("f")), ("request", digest("e")), ("principal", AGENTS["second"].id),
            ("base_sha", "f" * 40), ("task", "synthetic:task:other"),
        ):
            with self.subTest(key=key):
                self.refused("checkpoint_mismatch", self.save, approval=self.approval(**{key: wrong}))
        self.refused("suggestion_mismatch", self.save,
                     suggestion=Suggestion(self.suggestion.record, {"src/sum.py": CANARY.encode()}))
        wrong = self.world.speak("second", "task.order", {"lease": self.work.lease, "action": "release"})
        self.refused("holder_mismatch", self.save, release=wrong)
        self.assertEqual(list((self.directory / "checkpoints").glob("*.edit")), [])
        self.assertEqual(self.world.store.records.history("pipeline.checkpoint"), [])
        self.assert_private()

    def test_capacity_corruption_and_repeated_purge(self):
        limited = self.open_checkpoints(byte_limit=1)
        with mock.patch.object(self, "checkpoints", limited):
            self.refused("checkpoint_capacity_exceeded", self.save)
        self.save()
        self.checkpoints._blob(self.handle).write_bytes(b"damaged")
        self.refused("checkpoint_corrupt", self.resume)
        self.assertEqual(self.checkpoints.sweep()["purged"], 1)
        self.refused("new_authority_required", self.resume)
        self.assertFalse(self.checkpoints.purge(self.handle, self.release))

    def test_changed_base_and_revocation(self):
        self.save()
        self.world.heads[REPOSITORY] = "f" * 40
        self.refused("stale_base", self.resume)
        self.world.heads[REPOSITORY] = self.world.base
        self.world.store.revoke(self.handle)
        self.refused("revoked", self.resume)
        self.assertEqual(self.checkpoints.sweep(), {"purged": 1, "interrupted_files": 0})
        self.assertFalse(self.checkpoints._blob(self.handle).exists())

    def test_expiry_and_authenticated_purge(self):
        self.save()
        self.world.time = AFTER
        self.refused("checkpoint_expired", self.resume)
        wrong = self.world.speak("second", "task.order", {"lease": self.work.lease, "action": "release"})
        self.refused("holder_mismatch", self.checkpoints.purge, self.handle, wrong)
        self.assertTrue(self.checkpoints.purge(self.handle, self.release))
        self.assertFalse(self.checkpoints.purge(self.handle, self.release))

    def child_exit(self, run, method, owner):
        """End a real process at the boundary, before any enclosing context can finish."""
        pid = os.fork()
        if pid == 0:
            try:
                self.restart()
                owners = {"checkpoint": self.checkpoints, "filesystem": os, "suggesting": self.world.suggesting}
                with mock.patch.object(owners[owner], method, side_effect=lambda *a, **k: os._exit(79)):
                    run()
            finally:
                os._exit(4)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 79)
        self.restart()

    def test_kill_before_checkpoint_rename(self):
        self.child_exit(self.save, "replace", "filesystem")
        self.assertEqual(self.checkpoints.sweep(), {"purged": 0, "interrupted_files": 1})
        self.assertEqual(self.checkpoints.sweep(), {"purged": 0, "interrupted_files": 0})
        self.refused("new_authority_required", self.resume)
        self.assertEqual(self.world.ledger.count("inference.receipt"), 1)

    def test_kill_after_file_publish_before_custody_commit(self):
        self.child_exit(self.save, "_event", "checkpoint")
        self.assertEqual(self.checkpoints.sweep(), {"purged": 0, "interrupted_files": 1})
        self.assertEqual(self.checkpoints.sweep(), {"purged": 0, "interrupted_files": 0})
        self.refused("new_authority_required", self.resume)
        self.assertEqual(self.world.ledger.count("inference.receipt"), 1)
        self.assertEqual(snapshot(self.world.source), self.original)

    def test_kill_after_purge_removes_bytes_before_the_audit_commit(self):
        self.save()
        before = self.world.ledger.count("inference.attempt"), self.world.ledger.count("inference.receipt")
        self.child_exit(lambda: self.checkpoints.purge(self.handle, self.release), "_event", "checkpoint")
        self.assertFalse(self.checkpoints._blob(self.handle).exists())
        self.refused("new_authority_required", self.resume)
        self.refused("new_authority_required", self.save)
        self.assertEqual(self.checkpoints.sweep(), {"purged": 1, "interrupted_files": 0})
        self.assertEqual(self.checkpoints.sweep(), {"purged": 0, "interrupted_files": 0})
        self.assertFalse(self.checkpoints.purge(self.handle, self.release))
        self.assertEqual(before, (self.world.ledger.count("inference.attempt"), self.world.ledger.count("inference.receipt")))
        self.assertEqual(self.world.store.records.history("repair.worktree"), [])
        self.assertEqual(snapshot(self.world.source), self.original)
        self.assert_private()

    def test_kill_after_claim_before_tool_execution(self):
        self.save()
        self.world.end(self.suggestion.record["payload"]["asked_under"], who="writer", action="release", now=self.world.time)
        self.child_exit(self.resume, "_run_claimed", "suggesting")
        self.refused("execution_indeterminate", self.resume)
        self.assertEqual(self.checkpoints.sweep()["purged"], 1)
        self.assertEqual(self.world.proposing.recover({self.work.lease: self.release}), [])
        self.assertEqual(len(self.world.suggesting.recover({self.work.lease: self.release})), 1)
        self.assertEqual(self.world.suggesting.recover({}), [])
        self.assertEqual(self.world.store.records.history("repair.worktree"), [])
        self.assertEqual(self.world.store.records.history(SUGGESTION)[-1]["payload"]["outcome"], "failed")
        self.assertEqual(self.world.ledger.count("inference.receipt"), 1)
        self.assertEqual(snapshot(self.world.source), self.original)
        self.assertEqual(self.world.left_over(), [])
