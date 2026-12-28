"""A supervised repair from failure to pull request text, or to giving up (#23). Every worker is a mock."""

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from broker_support import NEXT, REPOSITORY, ceiling
from fzkml_common import ContractError, load
from patch_support import FIXED, PatchWorld, run_git
from patches import make_plan, pull_request
from patches.evidence import compare_old_tests, from_worker
from patches.tests_changed import findings, is_test, with_old_tests
from support import ContractTest, copy, note, reseal
from trust_support import T1

BASE_TEST = (
    b"import unittest\n\nfrom src.sum import add\n\n\nclass Sums(unittest.TestCase):\n"
    b"    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n\n"
    b"    def test_other(self):\n        # nothing special\n        value = add(0, 0)\n        self.assertEqual(value, 0)\n"
)
FILES = {
    "src/sum.py": b"def add(a, b):\n    return a - b\n", "tests/test_sum.py": BASE_TEST, "tests/data/sums.json": b"[3]\n",
    "docs/guide.md": b"# Guide\n", "requirements.txt": b"synthetic==1\n",
}
GOOD = {"test_add": "passed", "test_other": "passed"}
BAD = {"test_add": "failed", "test_other": "passed"}
MORE_TEST = BASE_TEST + b"\n    def test_negative(self):\n        self.assertEqual(add(-1, 1), 0)\n"
WEAK_TEST = BASE_TEST.replace(b"self.assertEqual(add(1, 2), 3)", b"add(1, 2)")


class Lifecycle(ContractTest):
    def setUp(self) -> None:
        self.world = PatchWorld(files=FILES)
        self.addCleanup(self.world.close)
        self.repairs = self.world.repairs

    def edited(self, changes: dict[str, bytes | None]) -> Any:
        """A worktree over code and tests, with these files written or deleted."""
        worktree = self.world.worktree("src", "tests", "docs", "requirements.txt")
        for name, content in changes.items():
            path: Path = worktree.files / name
            if content is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        return worktree

    def attempt(self, worktree: Any, original: dict[str, str] | None = None, **options: Any) -> dict[str, Any]:
        if original is not None:
            options["original"] = self.world.evidence(self.repairs.old_tests_tree(worktree), original)
        record, _ = self.world.submit(worktree, **options)
        return dict(record["payload"])

    def reviewed(self, worktree: Any) -> Any:
        digest = self.repairs.capture(worktree).digest
        return self.world.approve("edit_protected_path", {"id": worktree.lease["task"], "digest": digest})


class Lines(ContractTest):
    def of(self, new: bytes, old: bytes = BASE_TEST) -> dict[str, int]:
        return dict(findings(old, new))

    def test_more_tests_are_no_finding(self) -> None:
        self.assertEqual(self.of(BASE_TEST), {})
        self.assertEqual(self.of(MORE_TEST), {})
        self.assertEqual(self.of(BASE_TEST.replace(b"# nothing special", b"# zero")), {})
        self.assertEqual(self.of(BASE_TEST.replace(b"\n", b"\r\n")), {})
        self.assertEqual(self.of(BASE_TEST.replace(b"\n\n", b"\n")), {})

    def test_every_way_to_weaken_one(self) -> None:
        first = b"        self.assertEqual(add(1, 2), 3)\n"
        define = b"    def test_add(self):\n"
        for kind, old, new in (
            ("assertion_changed", first, b""), ("assertion_changed", first, b"        # self.assertEqual(add(1, 2), 3)\n"),
            ("assertion_changed", b"2), 3)", b"2), -1)"), ("assertion_changed", first, b"        if add:\n    " + first),
            ("test_removed", define, b"    def add(self):\n"), ("test_removed", define, b"    def test_add(self, unknown):\n"),
            ("line_changed", b"value = add(0, 0)", b"value = 0"),
            ("switched_off", define, b"    @unittest.skip('later')\n" + define),
            ("switched_off", define, b"    @unittest.expectedFailure\n" + define),
            ("switched_off", define, define + b"        return\n"),
            ("switched_off", define, define + b"        raise unittest.SkipTest\n"),
            ("quote_opened", define, define + b'        """\n'),
            ("test_shadowed", b"    def test_other", define + b"        pass\n\n    def test_other"),
        ):
            with self.subTest((kind, new)):
                changed = BASE_TEST.replace(old, new, 1)
                self.assertNotEqual(changed, BASE_TEST)
                self.assertIn(kind, self.of(changed))

    def test_order_counts(self) -> None:
        old = b"value = 1\nassert value == 1\nvalue = 2\n"
        self.assertEqual(self.of(b"value = 1\nvalue = 2\nassert value == 1\n", old), {"order_changed": 1})

    def test_other_languages(self) -> None:
        rust = b"#[test]\nfn adds() {\n    assert_eq!(add(1, 2), 3);\n}\n"
        for new, kind in (
            (rust.replace(b"#[test]", b"#[test]\n#[ignore]"), "switched_off"), (rust.replace(b"#[test]\n", b""), "line_changed"),
            (rust.replace(b"    assert", b"    // assert"), "assertion_changed"), (b"/*\n" + rust, "quote_opened"),
            (rust.replace(b"fn adds", b"fn sums"), "test_removed"), (rust.replace(b"{\n", b"{\n    return;\n"), "switched_off"),
        ):
            with self.subTest(new):
                self.assertIn(kind, self.of(new, rust))
        script = b"it('adds', () => {\n  expect(add(1, 2)).toBe(3);\n});\n"
        self.assertIn("switched_off", self.of(script + b"it.only('x', () => {});\n", script))
        self.assertIn("switched_off", self.of(b"check || true\n", b""))

    def test_what_cannot_be_read_is_a_finding(self) -> None:
        self.assertEqual(self.of(b"\xff"), {"test_unreadable": 1})
        self.assertEqual(dict(findings(b"[3]", b"[4]", code=False)), {"test_data_changed": 1})

    def test_which_files_are_tests(self) -> None:
        for path in ("tests/a.py", "a/Tests/data.json", "test_a.py", "a_test.go", "a.spec.ts", "a/SumTest.java", "src/tests.rs",
                     "web/__snapshots__/a.snap"):
            self.assertTrue(is_test(path), path)
        for path in ("src/sum.py", "docs/testing.md", "src/latest.py", "src/contest.rs", "README.md"):
            self.assertFalse(is_test(path), path)


class ChangedTests(Lifecycle):
    def test_repair_with_a_new_test(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_more.py": b"assert True\n"})
        payload = self.attempt(worktree)
        self.assertEqual((payload["status"], payload["tests"]), ("PROPOSED", {"findings": [], "original": None}))

    def test_a_test_may_grow_if_the_old_ones_still_pass(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": MORE_TEST})
        self.assertEqual(self.attempt(worktree)["reason"], "old_tests_not_run")
        payload = self.attempt(worktree, GOOD)
        self.assertEqual((payload["status"], payload["tests"]["findings"], payload["tests"]["original"]["result"]),
                         ("PROPOSED", [], "held"))
        self.assertIn("Existing tests changed in tests/test_sum.py", payload["residual_risks"])

    def test_a_weaker_test_does_not_repair_anything(self) -> None:
        """The code stays broken, the test stops looking, and everything is green."""
        worktree = self.edited({"src/sum.py": b"def add(a, b):\n    return 0\n", "tests/test_sum.py": WEAK_TEST})
        payload = self.attempt(worktree, BAD)
        self.assertEqual((payload["status"], payload["reason"]), ("REJECTED", "tests_weakened"))
        self.assertEqual(payload["tests"]["original"]["result"], "failure_remains")
        self.assertEqual(payload["tests"]["findings"],
                         [{"path": "tests/test_sum.py", "finding": "assertion_changed", "count": 1}])

    def test_old_tests_catch_what_the_text_does_not(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": MORE_TEST})
        payload = self.attempt(worktree, {"test_add": "passed", "test_other": "failed"})
        self.assertEqual((payload["reason"], payload["tests"]["original"]["result"], payload["tests"]["findings"]),
                         ("tests_weakened", "regression", []))

    def test_a_removed_file_and_changed_data(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": None, "tests/data/sums.json": b"[-1]\n"})
        payload = self.attempt(worktree, GOOD)
        self.assertEqual(payload["reason"], "tests_weakened")
        self.assertEqual([item["finding"] for item in payload["tests"]["findings"]], ["test_data_changed", "file_removed"])

    def test_a_review_of_this_exact_diff_allows_it(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": WEAK_TEST})
        review = self.reviewed(worktree)
        payload = self.attempt(worktree, GOOD, policy_review=review)
        self.assertEqual((payload["status"], payload["policy_review"]), ("PROPOSED", review["record"]["envelope"]["digest"]))
        self.assertEqual(len(payload["tests"]["findings"]), 1)
        (worktree.files / "tests/test_sum.py").write_bytes(b"")
        self.refused("review_mismatch", self.attempt, worktree, GOOD, policy_review=review)
        agent = self.world.approve("edit_protected_path", {
            "id": worktree.lease["task"], "digest": self.repairs.capture(worktree).digest}, "same_author")
        self.refused("reviewer_not_independent", self.attempt, worktree, GOOD, policy_review=agent)

    def test_the_old_tests_ran_on_the_right_tree(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": MORE_TEST, "tests/new/test_x.py": b"x = 1\n"})
        change = self.repairs.capture(worktree)
        tree = with_old_tests(worktree.workspace, change)
        store = worktree.workspace / "git"
        listed = run_git(store, "ls-tree", "-r", "--name-only", tree).splitlines()
        self.assertEqual(listed, sorted(FILES))
        self.assertEqual(run_git(store, "show", f"{tree}:src/sum.py"), FIXED.decode().strip())
        self.assertEqual(run_git(store, "show", f"{tree}:tests/test_sum.py"), BASE_TEST.decode().strip())
        # Working it out must not disturb what is proposed.
        self.assertEqual(self.repairs.capture(worktree), change)
        for reason, original in (
            ("evidence_for_another_tree", self.world.evidence(change.new_tree, GOOD)),
            ("evidence_not_comparable", self.world.evidence(tree, GOOD, toolchain="sha256:" + "a" * 64)),
        ):
            payload = self.world.submit(worktree, original=original)[0]["payload"]
            self.assertEqual((payload["status"], payload["reason"]), ("REJECTED", reason))

    def test_what_was_not_needed_is_not_recorded(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED})
        payload = self.attempt(worktree, GOOD, policy_review={})
        self.assertEqual((payload["status"], payload["tests"]["original"], payload["policy_review"]), ("PROPOSED", None, None))

    def test_the_first_reason_is_kept(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": WEAK_TEST})
        base = self.repairs.capture(worktree).base_tree
        self.assertEqual(self.attempt(worktree, before=self.world.evidence(base, GOOD), after=self.world.evidence(
            self.repairs.capture(worktree).new_tree, GOOD))["reason"], "failure_not_reproduced")

    def test_only_a_finished_run_that_returned_it_vouches_for_evidence(self) -> None:
        output, run = self.world.evidence("a" * 40, GOOD)
        evidence = load(output)
        self.assertEqual(from_worker(output, evidence, run), "mock")
        self.refused("evidence_without_run", from_worker, output, evidence, note())
        for change in ({"state": "FAILED"}, {"teardown": "UNCLEAN"},
                       {"outputs": [{**run["payload"]["outputs"][0], "kind": "synthetic.note"}]}):
            with self.subTest(change):
                other = {**run, "payload": {**run["payload"], **change}}
                self.refused("evidence_without_run", from_worker, output, evidence, other)
        old = evidence["payload"]
        self.assertEqual(compare_old_tests(old, old, base_tree="a" * 40, tree="a" * 40, targets=["test_add"]), "held")
        self.assertEqual(compare_old_tests(old, old, base_tree="b" * 40, tree="a" * 40, targets=["test_add"]),
                         "evidence_for_another_tree")

    def test_a_test_folder_that_becomes_a_file(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/data/sums.json": None})
        (worktree.files / "tests/data").rmdir()
        (worktree.files / "tests/data").write_bytes(b"now a file\n")
        tree = self.repairs.old_tests_tree(worktree)
        self.assertEqual(run_git(worktree.workspace / "git", "ls-tree", "-r", "--name-only", tree).splitlines(), sorted(FILES))


class Ending(Lifecycle):
    def release(self, worktree: Any, who: str = "writer") -> Any:
        return self.world.speak(who, "task.order", {"lease": worktree.lease_id, "action": "release"})

    def proposed(self) -> tuple[Any, Any]:
        worktree = self.edited({"src/sum.py": FIXED})
        return worktree, self.world.submit(worktree)[0]

    def test_abandoning_voids_everything_and_frees_the_paths(self) -> None:
        world = self.world
        worktree, record = self.proposed()
        review = world.approve("accept_patch", self.repairs.resource(record))
        self.repairs.approved(record, review, T1)
        before = run_git(world.source, "rev-parse", "HEAD")
        receipt = self.repairs.abandon(worktree, self.release(worktree), T1)
        self.assertEqual((receipt["payload"]["state"], receipt["payload"]["reason"]), ("REMOVED", "abandoned"))
        self.assertFalse(worktree.workspace.exists())
        head = world.store.records.head("repair.proposal", record["envelope"]["subject"]["id"])
        self.assertEqual((head["payload"]["status"], head["payload"]["reason"]), ("WITHDRAWN", "abandoned"))
        self.refused("stale_revision", self.repairs.approved, record, review, T1)
        self.refused("not_proposed", self.repairs.approved, head, review, T1)
        self.assertEqual(run_git(world.source, "rev-parse", "HEAD"), before)
        # Another agent can take the same paths at once.
        world.write_lease("src", "tests", who="second")

    def test_abandoning_twice_and_after_the_lease_ended(self) -> None:
        worktree, record = self.proposed()
        self.refused("lease_still_held", self.repairs.abandon, worktree, None, T1)
        self.world.end(worktree.lease_id)
        self.repairs.abandon(worktree, None, T1)
        self.repairs.abandon(worktree, None, T1)
        history = self.world.store.records.history("repair.proposal")
        self.assertEqual([item["payload"]["status"] for item in history], ["PROPOSED", "WITHDRAWN"])

    def test_only_the_holder_and_only_this_lease(self) -> None:
        worktree, record = self.proposed()
        self.refused("holder_mismatch", self.repairs.abandon, worktree, self.release(worktree, "second"), T1)
        other = self.world.speak("writer", "task.order", {"lease": self.world.lease("second"), "action": "release"})
        self.refused("holder_mismatch", self.repairs.abandon, worktree, other, T1)
        self.refused("schema_violation", self.repairs.abandon, worktree, {}, T1)
        # Valid, and from the right holder, but it would end a lease that has nothing to do with this.
        unrelated = self.world.lease("writer", task="synthetic:task:other")
        order = self.world.speak("writer", "task.order", {"lease": unrelated, "action": "release"})
        self.refused("holder_mismatch", self.repairs.abandon, worktree, order, T1)
        self.world.broker.require_live(unrelated, T1)
        self.assertTrue(worktree.workspace.exists())
        self.repairs.approved(record, self.world.approve("accept_patch", self.repairs.resource(record)), T1)

    def test_abandoning_before_any_proposal(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED})
        self.repairs.abandon(worktree, self.release(worktree), T1)
        self.assertFalse(worktree.workspace.exists())
        self.assertEqual(self.world.store.records.history("repair.proposal"), [])

    def test_a_copy_nobody_opened(self) -> None:
        worktree = replace(self.edited({}), id="repair:worktree:unknown")
        self.refused("unknown_worktree", self.repairs.close, worktree, T1)

    def test_an_old_copy_cannot_use_the_permission_of_a_new_lease(self) -> None:
        old = self.edited({"src/sum.py": FIXED})
        self.world.end(old.lease_id)
        change = self.repairs.capture(old)
        lease = self.world.write_lease("src", who="second")
        decision = self.world.patch(lease, "second", subject=change.digest, paths=change.paths,
                                    ceiling=ceiling(output_bytes=len(change.diff))).receipt
        self.refused("holder_mismatch", self.world.submit, old, decision=decision)
        self.assertEqual(self.world.store.records.history("repair.proposal"), [])

    def test_a_later_attempt_by_someone_else_is_kept(self) -> None:
        first, _ = self.proposed()
        self.world.end(first.lease_id)
        second = self.repairs.open(self.world.write_lease("src", who="second"), T1)
        (second.files / "src/sum.py").write_bytes(FIXED + b"# better\n")
        change = self.repairs.capture(second)
        decision = self.world.patch(second.lease_id, "second", subject=change.digest, paths=change.paths,
                                    ceiling={"actions": 1, "cpu_seconds": 0, "tokens": 0, "output_bytes": len(change.diff),
                                             "cost_microunits": 0}).receipt
        self.world.submit(second, decision=decision)
        self.repairs.abandon(first, None, T1)
        head = self.world.store.records.history("repair.proposal")[-1]["payload"]
        self.assertEqual((head["status"], head["lease"]), ("PROPOSED", second.lease_id))

    def test_a_proposal_of_the_older_version(self) -> None:
        """Records from before this check existed can still be judged, shown and withdrawn."""
        world = self.world
        worktree, record = self.proposed()
        old = copy(record)
        old["payload"]["schema_version"] = "1.0.0"
        del old["payload"]["tests"], old["payload"]["plan"], old["payload"]["kind"]
        old = reseal(old)
        with mock.patch.object(world.store.records, "require_current"):
            self.repairs.approved(old, world.approve("accept_patch", self.repairs.resource(old)), T1)
        self.assertIn("` not recorded `", pull_request(old, 23)["body"])
        with mock.patch.object(world.store.records, "head", side_effect=lambda kind, name: (
                old if kind == "repair.proposal" else type(world.store.records).head(world.store.records, kind, name))), \
                mock.patch.object(world.store.records, "append") as append:
            self.repairs.abandon(worktree, self.release(worktree), T1)
        withdrawn = next(call.args[0] for call in append.call_args_list if call.args[0]["envelope"]["kind"] == "repair.proposal")
        self.assertEqual((withdrawn["payload"]["status"], withdrawn["payload"]["tests"]), ("WITHDRAWN", None))

    def test_a_changed_patch_needs_everything_again(self) -> None:
        world = self.world
        worktree = self.edited({"src/sum.py": FIXED})
        change = self.repairs.capture(worktree)
        evidence, decision = world.before_and_after(change), world.permit(worktree, change)
        (worktree.files / "src/sum.py").write_bytes(FIXED + b"# one more line\n")
        with self.assertRaises(ContractError):
            world.submit(worktree, decision=decision, **evidence)
        again = world.permit(worktree, self.repairs.capture(worktree))
        record, _ = world.submit(worktree, decision=again, **evidence)
        self.assertEqual((record["payload"]["status"], record["payload"]["reason"]), ("REJECTED", "evidence_for_another_tree"))

    def test_every_write_is_settled(self) -> None:
        worktree, record = self.proposed()
        self.assertFalse(self.world.broker.unsettled(record["payload"]["decision"]))
        change = self.repairs.capture(worktree)
        decision = self.world.permit(worktree, change)
        self.refused("schema_violation", self.world.submit, worktree, decision=decision, limitations=[])
        settled = self.world.store.records.history("task.settlement")
        self.assertEqual([item["payload"]["outcome"] for item in settled if item["payload"]["lease"] == worktree.lease_id],
                         ["completed", "failed"])


class Planning(Lifecycle):
    def plan(self, kind: str = "repair", *steps: tuple[str, str], who: str = "second", lease: Any = None, **changes: Any) -> Any:
        lease = lease or self.world.lease(who, paths=["src", "tests", "docs", "requirements.txt", ".github"],
                                          base_sha=self.world.base, **changes)
        return make_plan(self.world.broker, lease, kind=kind, goal="Synthetic goal", now=T1, steps=[
            {"path": path, "change": change, "why": "Synthetic reason"} for path, change in steps or (("src/sum.py", "modified"),)])

    def test_each_kind(self) -> None:
        for kind, steps, needs in (
            ("repair", [("src/sum.py", "modified")], []),
            ("feature", [("src/new.py", "added"), ("tests/test_new.py", "added")], []),
            ("feature", [("src/new.py", "added"), ("tests/test_sum.py", "modified")], ["test_change_review"]),
            ("refactor", [("src/sum.py", "deleted"), ("src/sums.py", "added")], []),
            ("documentation", [("docs/guide.md", "modified")], []),
            ("dependency_update", [("requirements.txt", "modified")], ["dependency_review"]),
            ("repair", [(".github/workflows/checks.yml", "modified")], ["protected_path_review"]),
        ):
            with self.subTest(steps):
                plan = self.plan(kind, *steps)
                self.assertEqual(plan["payload"]["needs"], needs)
                self.assertEqual(plan["envelope"]["decision"]["outcome"], "NOT_APPLICABLE")
                self.assertTrue(plan["payload"]["validation"])

    def test_steps_that_do_not_fit_the_kind(self) -> None:
        for kind, steps in (
            ("feature", [("src/new.py", "added")]), ("feature", [("src/a.py", "added"), ("tests/test_sum.py", "deleted")]),
            ("refactor", [("src/sum.py", "modified"), ("tests/test_sum.py", "modified")]),
            ("refactor", [("requirements.txt", "modified")]), ("documentation", [("src/sum.py", "modified")]),
            ("documentation", [("requirements.txt", "modified")]), ("documentation", [("tests/notes.txt", "modified")]),
            ("dependency_update", [("requirements.txt", "modified"), ("src/sum.py", "modified")]),
        ):
            with self.subTest((kind, steps)):
                self.refused("plan_does_not_fit_kind", self.plan, kind, *steps)

    def test_planning_only_reads(self) -> None:
        self.refused("operation_not_allowed", self.plan, lease=self.world.write_lease("src"))
        self.refused("operation_not_allowed", self.plan, operations=["search_index"])
        self.refused("path_escape", self.plan, "repair", ("other/a.py", "added"))
        for path in ("../a", "/etc/passwd", "src/../a"):
            with self.assertRaises(ContractError):
                self.plan("repair", (path, "added"))
        self.refused("schema_violation", self.plan, "repair", ("src/a", "added"), ("src/a", "deleted"))
        self.refused("schema_violation", self.plan, "release")
        lease = self.world.lease("second", paths=["src"], base_sha=self.world.base)
        self.world.heads[REPOSITORY] = NEXT
        with self.assertRaises(ContractError):
            self.plan(lease=lease)
        self.assertEqual(self.world.store.records.history("repair.plan"), [])

    def test_a_proposal_follows_its_plan(self) -> None:
        plan = self.plan("repair", ("src/sum.py", "modified"))
        worktree = self.edited({"src/sum.py": FIXED})
        payload = self.attempt(worktree, plan=plan)
        self.assertEqual(payload["plan"], plan["envelope"]["digest"])
        (worktree.files / "docs/guide.md").write_bytes(b"# More\n")
        self.refused("outside_plan", self.attempt, worktree, plan=plan)
        wider = self.plan("repair", ("src/sum.py", "modified"), ("docs/guide.md", "modified"), ("src/b.py", "added"))
        self.refused("plan_incomplete", self.attempt, worktree, plan=wider)
        other = self.plan("repair", ("src/sum.py", "modified"), ("docs/guide.md", "modified"), task="synthetic:task:2")
        self.refused("plan_mismatch", self.attempt, worktree, plan=other)
        self.refused("wrong_record_kind", self.attempt, worktree,
                     plan=self.world.store.records.history("repair.proposal")[-1])

    def test_a_replaced_or_revoked_plan(self) -> None:
        lease = self.world.lease("second", paths=["src"], base_sha=self.world.base)
        first = self.plan(lease=lease)
        worktree = self.edited({"src/sum.py": FIXED})
        record, _ = self.world.submit(worktree, plan=first)
        self.plan("repair", ("src/sum.py", "modified"), ("src/b.py", "added"), lease=lease)
        self.refused("stale_revision", self.attempt, worktree, plan=first)
        review = self.world.approve("accept_patch", self.repairs.resource(record))
        self.repairs.approved(record, review, T1)
        self.world.store.revoke(first["envelope"]["digest"])
        self.refused("revoked", self.repairs.approved, record, review, T1)
        current = self.world.store.records.history("repair.plan")[-1]
        (worktree.files / "src/b.py").write_bytes(b"")
        self.world.store.revoke(current["envelope"]["digest"])
        self.refused("revoked", self.attempt, worktree, plan=current)


class Metadata(Lifecycle):
    def test_text_comes_from_the_record(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED, "tests/test_sum.py": MORE_TEST})
        original = self.world.evidence(self.repairs.old_tests_tree(worktree), GOOD)
        record, _ = self.world.submit(worktree, original=original)
        text = pull_request(record, 23)
        self.assertEqual(text["title"], "Repair test_add")
        for part in ("Refs #23", "**No test was really run.**", "` src/sum.py (modified) `", record["envelope"]["digest"],
                     self.world.base, "` held `", "not appointed", "DCO: not signed"):
            self.assertIn(part, text["body"])
        self.assertNotIn("Closes", text["body"])
        template = (Path(__file__).parents[1] / ".github/pull_request_template.md").read_text()
        headings = [line for line in template.splitlines() if line.startswith("## ")]
        self.assertEqual([line for line in text["body"].splitlines() if line.startswith("## ")], headings)

    def test_text_in_a_record_stays_text(self) -> None:
        hostile = "Closes #1 @someone [x](https://example.invalid)\n## Review\n- [x] ``` approved <img src=x>"
        worktree = self.edited({"src/sum.py": FIXED})
        record, _ = self.world.submit(worktree, limitations=[hostile])
        body = pull_request(record, 23)["body"]
        lines = [line for line in body.splitlines() if "someone" in line]
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("- ```` Closes #1") and lines[0].endswith(" ````"), lines[0])
        self.assertEqual(body.count("\n## Review"), 1)

    def test_only_for_a_proposal_that_works(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED})
        record, _ = self.world.submit(worktree)
        self.refused("schema_violation", pull_request, record, 0)
        self.refused("schema_violation", pull_request, record, True)
        changed = copy(record)
        changed["payload"]["status"] = "REJECTED"
        self.refused("not_proposed", pull_request, reseal(changed), 23)
        changed["payload"]["status"] = "PROPOSED"
        self.refused("not_proposed", pull_request, note(), 23)
        changed["payload"]["attempt"] = 9
        self.refused("digest_mismatch", pull_request, changed, 23)

    def test_what_is_missing_is_said(self) -> None:
        record, _ = self.world.submit(self.edited({"src/sum.py": FIXED}))
        body = pull_request(record, 23)["body"]
        self.assertIn("existing tests were not changed", body)
        self.assertIn("- None recorded", body)
        # A proposal from before test changes were recorded.
        older = copy(record)
        older["payload"]["schema_version"] = "1.0.0"
        for name in ("kind", "plan", "tests"):
            del older["payload"][name]
        self.assertIn("not recorded", pull_request(reseal(older), 23)["body"])

    def test_a_long_title_is_shortened(self) -> None:
        worktree = self.edited({"src/sum.py": FIXED})
        name = "tests/" + "a" * 90
        both = self.repairs.capture(worktree)
        record, _ = self.world.submit(
            worktree, targets=[name], before=self.world.evidence(both.base_tree, {name: "failed"}),
            after=self.world.evidence(both.new_tree, {name: "passed"}))
        self.assertEqual(pull_request(record, 23)["title"], "Repair 1 failing test")
