"""Each kind of work from its plan to its pull request text, and what it must not get away with (#23)."""

from typing import Any
from unittest import mock

from fzkml_common import ContractError
from patches import make_plan, pull_request, replay
from trust_support import T1

from test_patch_lifecycle import BAD, FIXED, GOOD, MORE_TEST, Lifecycle

NEW, NEW_TEST = b"def double(a):\n    return 2 * a\n", b"def test_double():\n    assert double(2) == 4\n"
FEATURE = {"src/double.py": NEW, "tests/test_double.py": NEW_TEST}
CLEANER = b"def add(a, b):\n    total = a - b\n    return total\n"
SHOWN = {
    "repair": "repair_shown", "feature": "feature_shown", "refactor": "refactor_shown",
    "documentation": "no_code_changed", "dependency_update": "dependency_update_shown",
}


class Kinds(Lifecycle):
    def planned(self, kind: str, edit: dict[str, bytes | None]) -> tuple[Any, Any]:
        """The plan and a worktree in which exactly it was done."""
        lease = self.world.lease("second", paths=["src", "tests", "docs", "requirements.txt"], base_sha=self.world.base)
        worktree = self.edited(edit)
        plan = make_plan(self.world.broker, lease, kind=kind, goal="Synthetic goal", now=T1, steps=[
            {"path": item.path, "change": item.change, "why": "Synthetic reason"}
            for item in self.repairs.capture(worktree).files])
        return plan, worktree

    def propose(
        self, kind: str, edit: dict[str, bytes | None], before: dict[str, str] | None = None,
        after: dict[str, str] | None = None, **options: Any,
    ) -> Any:
        plan, self.worktree = self.planned(kind, edit)
        self.change = self.repairs.capture(self.worktree)
        start = self.repairs.new_tests_tree(self.worktree) if kind == "feature" else self.change.base_tree
        options = {
            "plan": plan, "targets": {"repair": ["test_add"], "feature": ["test_double"]}.get(kind, []),
            "before": self.world.evidence(start, before) if before else None,
            "after": self.world.evidence(self.change.new_tree, after) if after else None, **options,
        }
        record, self.diff = self.world.submit(self.worktree, **options)
        return record

    def rejected(self, reason: str, *given: Any, **options: Any) -> None:
        payload = self.propose(*given, **options)["payload"]
        self.assertEqual((payload["status"], payload["reason"]), ("REJECTED", reason))
        self.repairs.close(self.worktree, T1)
        self.world.end(self.worktree.lease_id)


class Lifecycles(Kinds):
    def finished(self, kind: str, title: str, *given: Any, **options: Any) -> str:
        """Propose, approve, write up, replay and give up again."""
        record = self.propose(kind, *given, **options)
        payload = record["payload"]
        self.assertEqual((payload["kind"], payload["status"], payload["reason"]), (kind, "PROPOSED", SHOWN[kind]))
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(payload["plan"], self.world.store.records.history("repair.plan")[-1]["envelope"]["digest"])
        self.repairs.approved(record, self.world.approve("accept_patch", self.repairs.resource(record)), T1)
        text = pull_request(record, 23)
        self.assertEqual(text["title"], title)
        self.assertIn(f"| Kind | {kind.replace('_', ' ')} |", text["body"])
        replay(self.world.source, self.world.base, self.diff, {
            "diff": payload["diff"]["digest"], "new_tree": payload["new_tree"], "base_tree": payload["base_tree"]})
        release = self.world.speak("writer", "task.order", {"lease": self.worktree.lease_id, "action": "release"})
        self.repairs.abandon(self.worktree, release, T1)
        self.assertEqual(self.world.store.records.history("repair.proposal")[-1]["payload"]["status"], "WITHDRAWN")
        self.refused("not_proposed", pull_request, self.world.store.records.history("repair.proposal")[-1], 23)
        return text["body"]

    def test_bug_fix(self) -> None:
        self.finished("repair", "Repair test_add", {"src/sum.py": FIXED}, BAD, GOOD)

    def test_feature_with_its_tests_first(self) -> None:
        body = self.finished("feature", "Add src/double.py and 1 more", FEATURE,
                             {**BAD, "test_double": "error"}, {**BAD, "test_double": "passed"})
        self.assertIn("- ` test_double `", body)

    def test_refactoring(self) -> None:
        body = self.finished("refactor", "Refactor src/sum.py", {"src/sum.py": CLEANER}, BAD, BAD)
        self.assertIn("| Failed before, passed after | 0 |", body)

    def test_documentation(self) -> None:
        body = self.finished("documentation", "Document docs/guide.md", {"docs/guide.md": b"# Better\n"},
                             test_map={"docs/guide.md": []})
        self.assertIn("No test was run. Only documentation changes.", body)
        self.assertEqual(self.world.backend.calls, [])

    def test_dependency_update(self) -> None:
        plan, worktree = self.planned("dependency_update", {"requirements.txt": b"synthetic==2\n"})
        review = self.reviewed(worktree)
        self.repairs.close(worktree, T1)
        self.world.end(worktree.lease_id)
        body = self.finished("dependency_update", "Update requirements.txt", {"requirements.txt": b"synthetic==2\n"},
                             BAD, BAD, policy_review=review)
        self.assertIn("Their source and licence rest on the review", body)
        self.assertEqual(plan["payload"]["needs"], ["dependency_review"])


class NotShown(Kinds):
    def test_a_feature_whose_tests_show_nothing(self) -> None:
        passes = {**BAD, "test_double": "passed"}
        # A new test that already passes on the old code does not test the feature.
        self.rejected("failure_not_reproduced", "feature", FEATURE, passes, passes)
        self.rejected("failure_remains", "feature", FEATURE, {**BAD, "test_double": "failed"},
                      {**BAD, "test_double": "skipped"})
        self.rejected("regression", "feature", FEATURE, {**BAD, "test_double": "failed"},
                      {"test_add": "failed", "test_other": "failed", "test_double": "passed"})

    def test_a_feature_whose_tests_ran_on_the_plain_base(self) -> None:
        plan, worktree = self.planned("feature", FEATURE)
        change = self.repairs.capture(worktree)
        self.assertNotIn(self.repairs.new_tests_tree(worktree), (change.base_tree, change.new_tree))
        payload = self.attempt(
            worktree, plan=plan, targets=["test_double"], before=self.world.evidence(change.base_tree, {"test_double": "error"}),
            after=self.world.evidence(change.new_tree, {"test_double": "passed"}))
        self.assertEqual((payload["status"], payload["reason"]), ("REJECTED", "evidence_for_another_tree"))

    def test_a_feature_that_extends_an_existing_test(self) -> None:
        """The old tests still have to pass on the new code, and they know nothing about the feature."""
        edit = {"src/sum.py": FIXED, "tests/test_sum.py": MORE_TEST}
        for old, status in ((GOOD, "PROPOSED"), ({"test_add": "passed", "test_other": "failed"}, "REJECTED")):
            plan, worktree = self.planned("feature", edit)
            change = self.repairs.capture(worktree)
            payload = self.attempt(
                worktree, old, plan=plan, targets=["test_negative"],
                before=self.world.evidence(self.repairs.new_tests_tree(worktree), {**BAD, "test_negative": "failed"}),
                after=self.world.evidence(change.new_tree, {**GOOD, "test_negative": "passed"}))
            self.assertEqual(payload["status"], status)
            self.world.end(worktree.lease_id)
            self.repairs.close(worktree, T1)

    def test_a_refactoring_that_changes_something(self) -> None:
        for reason, before, after in (
            ("behaviour_changed", BAD, GOOD), ("regression", GOOD, BAD),
            ("test_removed", GOOD, {"test_add": "passed"}), ("nothing_tested", {"test_add": "skipped"}, {"test_add": "skipped"}),
            ("behaviour_changed", GOOD, {**GOOD, "test_more": "passed"}),
        ):
            with self.subTest(reason):
                self.rejected(reason, "refactor", {"src/sum.py": CLEANER}, before, after)

    def test_a_dependency_nobody_reviewed(self) -> None:
        self.rejected("dependency_not_reviewed", "dependency_update", {"requirements.txt": b"synthetic==2\n"}, GOOD, GOOD)
        # Calling it a repair does not help.
        self.rejected("dependency_not_reviewed", "repair", {"src/sum.py": FIXED, "requirements.txt": b"synthetic==2\n"},
                      BAD, GOOD)
        _, other = self.planned("dependency_update", {"requirements.txt": b"synthetic==3\n"})
        review = self.reviewed(other)
        self.world.end(other.lease_id)
        self.refused("review_mismatch", self.propose, "dependency_update", {"requirements.txt": b"synthetic==2\n"},
                     GOOD, GOOD, policy_review=review)

    def test_evidence_fits_the_kind(self) -> None:
        docs, code = {"docs/guide.md": b"# Better\n"}, {"src/sum.py": CLEANER}
        for kind, edit, before, after, options in (
            ("documentation", docs, GOOD, GOOD, {}), ("documentation", docs, None, None, {"targets": ["test_add"]}),
            ("refactor", code, None, None, {}), ("refactor", code, GOOD, None, {}),
            ("refactor", code, BAD, GOOD, {"targets": ["test_add"]}), ("repair", code, BAD, GOOD, {"targets": []}),
        ):
            with self.subTest((kind, options)):
                self.refused("evidence_does_not_fit_kind", self.propose, kind, edit, before, after, **options)
                self.world.end(self.worktree.lease_id)
        # Without a plan it is a repair, so work cannot skip its tests by not having one.
        worktree = self.edited(docs)
        self.refused("evidence_does_not_fit_kind", self.attempt, worktree, before=None, after=None, targets=[])

    def test_a_text_file_that_is_a_program(self) -> None:
        self.refused("plan_does_not_fit_kind", self.planned, "documentation", {"docs/CMakeLists.txt": b"execute_process()\n"})


class Unfinished(Kinds):
    def test_a_killed_proposal_gives_its_paths_back(self) -> None:
        class Killed(BaseException):
            pass

        worktree = self.edited({"src/sum.py": FIXED})
        with mock.patch.object(self.repairs, "_propose", side_effect=Killed), \
                mock.patch.object(self.world.broker, "settle"), self.assertRaises(Killed):
            self.world.submit(worktree)
        self.world.end(worktree.lease_id)
        self.assertEqual(self.world.acquire("second", write=True, paths=["src"], base_sha=self.world.base).reason,
                         "writer_draining")
        self.assertEqual(self.repairs.recover(T1), [worktree.id])
        self.assertEqual(self.world.store.records.history("repair.proposal"), [])
        self.assertTrue(self.world.acquire("second", write=True, paths=["src"], base_sha=self.world.base).allowed)

    def test_only_the_open_copy_is_found(self) -> None:
        for _ in range(3):
            done = self.edited({"src/sum.py": FIXED})
            self.world.end(done.lease_id)
            self.repairs.close(done, T1)
        self.assertEqual(self.repairs.recover(T1), [])
        left = self.edited({"src/sum.py": FIXED})
        with mock.patch.object(self.world.store.records, "history", side_effect=AssertionError("reads everything")):
            self.assertEqual(self.repairs.recover(T1), [left.id])
            self.assertEqual(self.repairs.recover(T1), [])
            # Opened a second time, so an older record says that it was removed.
            self.repairs.open(left.lease_id, T1)
            self.assertEqual(self.repairs.recover(T1), [left.id])

    def test_withdrawing_without_the_copy(self) -> None:
        record = self.propose("repair", {"src/sum.py": FIXED}, BAD, GOOD)
        lease = self.worktree.lease_id
        self.refused("lease_still_held", self.repairs.withdraw, lease, T1)
        self.refused("unknown_lease", self.repairs.withdraw, "lease:" + "0" * 64, T1)
        self.world.end(lease)
        self.repairs.recover(T1)
        for _ in range(2):
            self.repairs.withdraw(lease, T1)
        history = self.world.store.records.history("repair.proposal")
        self.assertEqual([item["payload"]["status"] for item in history], ["PROPOSED", "WITHDRAWN"])
        self.refused("stale_revision", self.repairs.approved, record, None, T1)

    def test_a_copy_that_stays_keeps_the_paths_closed(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED})
        decision = self.world.permit(worktree, self.repairs.capture(worktree))
        self.world.broker.redeem(decision, operation="propose_patch", subject=decision["payload"]["subject"], now=T1, tracked=True)
        self.world.end(worktree.lease_id)
        with mock.patch("shutil.rmtree", side_effect=OSError), self.assertRaises(ContractError):
            self.repairs.recover(T1)
        self.assertEqual(self.world.acquire("second", write=True, paths=["src"], base_sha=self.world.base).reason,
                         "writer_draining")


# Imported for its helpers, not to run it again.
del Lifecycle
