"""Programme status: what is on main, and what is only said to be (#147)."""

import contextlib
import io
import json
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from fzkml_common import Record, canonical, verify
from programme_status import Repository, build, read_exports, render, seal_plan
from programme_status.__main__ import main, problems
from programme_status.snapshot import missing_objects
from programme_support import Programme, entry, plan
from support import NOW, ContractTest, copy, digest, note, reseal

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "docs" / "programme" / "status"
LATER, EARLIER = "2031-01-01T00:00:00Z", "2029-01-01T00:00:00Z"


def codes(report: dict[str, Any]) -> set[tuple[str, str]]:
    return {(item["code"], item["subject"]) for item in report["problems"]}


def pull(report: dict[str, Any], number: int) -> dict[str, Any]:
    found: dict[str, Any] = next(item for item in report["pulls"] if item["number"] == number)
    return found


def issue(report: dict[str, Any], number: int) -> dict[str, Any]:
    found: dict[str, Any] = next(item for item in report["issues"] if item["issue"] == number)
    return found


class Case(ContractTest):
    def setUp(self) -> None:
        self.world = Programme()
        self.addCleanup(self.world.close)
        self.history = self.world.history

    def lost(self, *files: tuple[str, str]) -> int:
        """Merged into its parent branch after that branch had gone to ``main``, like #123."""
        self.world.merged("parent", ("parent.txt", "1"))
        head = self.history.branch("lost", *files or (("lost.txt", "1"),), start="parent")
        return self.world.pull(head, self.history.merge("lost", into="parent"), issue=2, base="parent")


class Delivery(Case):
    def test_merged_into_main(self) -> None:
        number = self.world.merged("first", ("first.txt", "1"))
        report = self.world.report()
        self.assertEqual((pull(report, number)["delivery"], issue(report, 1)["delivery"]), ("ON_BASE", "ON_BASE"))
        self.assertEqual((issue(report, 1)["checks"], issue(report, 1)["acceptance"], report["problems"]), ("PASSED", "NONE", []))
        self.assertEqual((issue(report, 2)["delivery"], issue(report, 2)["checks"]), ("NONE", "NOT_APPLICABLE"))

    def test_merged_into_a_stale_parent_is_not_on_main(self) -> None:
        number = self.lost()
        report = self.world.report()
        self.assertEqual(pull(report, number)["delivery"], "NOT_ON_BASE")
        self.assertEqual(issue(report, 2)["delivery"], "PARTIAL")
        self.assertEqual(issue(report, 2)["checks"], "NOT_APPLICABLE")
        self.assertIn(("merged_into_another_branch", str(number)), codes(report))

    def test_a_parent_that_reaches_main_later_brings_it_along(self) -> None:
        number = self.lost()
        self.history.merge("parent")
        self.assertEqual(pull(self.world.report(), number)["delivery"], "ON_BASE")

    def test_the_same_commits_in_a_later_change_replace_it(self) -> None:
        number = self.lost(("lost.txt", "1"), ("more.txt", "2"))
        again = self.world.merged("again", ("lost.txt", "1"), ("more.txt", "2"), ("extra.txt", "3"), issue=2)
        report = self.world.report(plan(replacements=[(number, again)]))
        self.assertEqual((pull(report, number)["delivery"], pull(report, number)["by"]), ("SUPERSEDED", again))
        self.assertEqual((issue(report, 2)["delivery"], report["problems"]), ("ON_BASE", []))

    def test_one_squashed_commit_replaces_it(self) -> None:
        number = self.lost(("lost.txt", "1"), ("more.txt", "2"))
        self.history.git("checkout", "-q", "-b", "squash", "main")
        for path, text in (("lost.txt", "1"), ("more.txt", "2")):
            (self.history.root / path).write_text(text)
        head = self.history.commit("lost.txt", "1")
        again = self.world.pull(head, self.history.merge("squash"), issue=2)
        self.assertEqual(pull(self.world.report(plan(replacements=[(number, again)])), number)["delivery"], "SUPERSEDED")

    def test_without_a_written_replacement_nothing_is_guessed(self) -> None:
        number = self.lost()
        self.world.merged("again", ("lost.txt", "1"), issue=2)
        self.assertEqual(pull(self.world.report(), number)["delivery"], "NOT_ON_BASE")

    def test_a_replacement_with_other_or_fewer_changes_is_unknown(self) -> None:
        number = self.lost(("lost.txt", "1"), ("more.txt", "2"))
        for name, files in (("spacing", (("lost.txt", " 1"), ("more.txt", "2"))), ("other", (("lost.txt", "9"), ("more.txt", "8"))), ("fewer", (("less.txt", "1"),))):
            again = self.world.merged(name, *files, issue=2)
            report = self.world.report(plan(replacements=[(number, again)]))
            self.assertEqual(pull(report, number)["delivery"], "UNKNOWN", name)
            self.assertIn(("replacement_not_proven", str(number)), codes(report))
            self.assertEqual(issue(report, 2)["delivery"], "UNKNOWN")

    def test_a_replacement_that_is_not_on_main_itself_is_unknown(self) -> None:
        number = self.lost()
        self.history.branch("side")
        head = self.history.branch("again", ("lost.txt", "1"), start="side")
        again = self.world.pull(head, self.history.merge("again", into="side"), issue=2, base="side")
        self.assertEqual(pull(self.world.report(plan(replacements=[(number, again)])), number)["delivery"], "UNKNOWN")

    def test_a_change_that_is_on_main_and_replaced_is_contradictory(self) -> None:
        first, second = self.world.merged("one", ("one.txt", "1")), self.world.merged("two", ("two.txt", "1"))
        report = self.world.report(plan(replacements=[(first, second)]))
        self.assertEqual(pull(report, first)["reasons"], ["on_base_and_replaced"])
        self.assertEqual(pull(report, first)["delivery"], "UNKNOWN")

    def test_a_merged_flag_that_history_denies_is_unknown(self) -> None:
        head = self.history.branch("claimed", ("claimed.txt", "1"))
        self.history.git("branch", "aside", "main")
        number = self.world.pull(head, self.history.merge("claimed", into="aside"), base="main")
        self.assertEqual(pull(self.world.report(), number)["reasons"], ["merged_after_base"])  # It may still be coming.
        self.world.merged("next", ("next.txt", "1"), issue=2)
        report = self.world.report()
        self.assertEqual(pull(report, number)["reasons"], ["merged_flag_contradicts_history"])
        self.assertEqual(issue(report, 1)["delivery"], "UNKNOWN")

    def test_a_commit_missing_from_the_clone_is_unknown(self) -> None:
        number = self.world.pull("a" * 40, "b" * 40)
        report = self.world.report()
        self.assertEqual((pull(report, number)["delivery"], pull(report, number)["reasons"]), ("UNKNOWN", ["commit_not_in_clone"]))

    def test_open_closed_and_conflicting(self) -> None:
        number = self.world.pull(self.history.branch("open", ("open.txt", "1")), state="open")
        closed = self.world.pull(self.history.branch("closed", ("closed.txt", "1")), issue=2)
        self.world.conflicts[number] = True
        report = self.world.report()
        self.assertEqual((pull(report, number)["delivery"], pull(report, closed)["delivery"]), ("OPEN", "CLOSED"))
        self.assertEqual((issue(report, 1)["delivery"], issue(report, 2)["delivery"]), ("OPEN", "NONE"))
        self.assertEqual(codes(report), {("merge_conflict", str(number))})

    def test_an_open_change_beside_a_merged_one_is_partial(self) -> None:
        self.world.merged("first", ("first.txt", "1"))
        self.world.pull(self.history.branch("open", ("open.txt", "1")), state="open")
        report = self.world.report()
        self.assertEqual((issue(report, 1)["delivery"], report["classes"]["open_work"], report["classes"]["partial"]), ("PARTIAL", [1, 2], [1]))

    def test_the_base_moves_and_the_answer_with_it(self) -> None:
        before = self.history.head()
        number = self.world.merged("first", ("first.txt", "1"))
        self.assertEqual((pull(self.world.report(base=before), number)["delivery"], pull(self.world.report(base=before), number)["reasons"]),
                         ("UNKNOWN", ["merged_after_base"]))
        self.assertEqual(pull(self.world.report(), number)["delivery"], "ON_BASE")


class HistoricalObjects(Case):
    def test_exact_merge_restores_replacement_after_stack_branch_deleted(self) -> None:
        number = self.lost()
        head, merge = self.world.pulls[-1]["head"], self.world.pulls[-1]["merge_commit"]
        again = self.world.merged("again", ("lost.txt", "1"), issue=2)
        written = plan(replacements=[(number, again)])
        base = self.history.head()
        self.history.git("branch", "-D", "parent")
        # A local fixture server can retain unreferenced objects, as GitHub can retain PR objects.
        self.history.git("config", "uploadpack.allowAnySHA1InWant", "true")
        clone = self.history.root / "clone"
        self.history.git("clone", "--no-local", "--single-branch", "--no-tags", str(self.history.root), str(clone))
        self.history.git("-C", str(clone), "fetch", "--no-tags", "origin", f"{head}:refs/audit/pull-head")
        repository = Repository(clone)
        exports = {"pulls": self.world.pulls}
        [needed] = missing_objects(exports, repository, base)
        self.assertEqual((needed["commit"], needed["uses"]), (merge, [f"pull:{number}:merge"]))
        self.assertEqual(pull(self.world.report(written, repository=repository), number)["delivery"], "UNKNOWN")
        self.history.git("-C", str(clone), "fetch", *needed["fetch_args"])
        self.assertEqual(missing_objects(exports, repository, base), [])
        self.assertEqual(pull(self.world.report(written, repository=repository), number)["delivery"], "SUPERSEDED")

    def test_unavailable_merge_stays_reported_and_open_preview_is_ignored(self) -> None:
        head, absent = self.history.branch("lost-head", ("lost.txt", "1")), "a" * 40
        number = self.world.pull(head, absent, base="deleted")
        self.world.pull(head, state="open")
        self.world.pulls[-1]["merge_commit"] = "b" * 40
        repository = Repository(self.history.root)
        [needed] = missing_objects({"pulls": self.world.pulls}, repository, self.history.head())
        self.assertEqual((needed["commit"], needed["uses"]), (absent, [f"pull:{number}:merge"]))
        self.assertEqual(pull(self.world.report(), number)["reasons"], ["commit_not_in_clone"])
        self.world.pulls[0]["merge_commit"] = "refs/heads/main"
        self.refused("invalid_commit", missing_objects, {"pulls": self.world.pulls}, repository, self.history.head())


class Shapes(Case):
    """Stacks and squashes, where the flag, the commits and the content disagree."""

    def stack(self, *names: str) -> dict[str, int]:
        """Each branch starts at the one before it, and each pull request goes into that one. Nothing is merged yet."""
        heads, before = {}, "main"
        for name in names:
            heads[name] = self.history.branch(name, (f"{name}.txt", "1"), start=before)
            before = name
        return heads

    def test_a_stack_merged_from_the_top_down_is_all_on_main(self) -> None:
        heads = self.stack("one", "two", "three")
        three = self.world.pull(heads["three"], self.history.merge("three", into="two"), base="two")
        two = self.world.pull(self.history.git("rev-parse", "two"), self.history.merge("two", into="one"), base="one")
        one = self.world.pull(self.history.git("rev-parse", "one"), self.history.merge("one"))
        report = self.world.report()
        self.assertEqual([pull(report, number)["delivery"] for number in (one, two, three)], ["ON_BASE"] * 3)
        self.assertEqual(report["problems"], [])

    def test_a_stack_merged_from_the_bottom_up_loses_the_rest(self) -> None:
        heads = self.stack("one", "two", "three")
        one = self.world.pull(heads["one"], self.history.merge("one"))
        two = self.world.pull(heads["two"], self.history.merge("two", into="one"), base="one")
        three = self.world.pull(heads["three"], self.history.merge("three", into="two"), base="two", issue=2)
        report = self.world.report()
        self.assertEqual([pull(report, number)["delivery"] for number in (one, two, three)], ["ON_BASE", "NOT_ON_BASE", "NOT_ON_BASE"])
        self.assertEqual(report["classes"]["partial"], [1, 2])
        self.assertEqual(report["classes"]["merged"], [1])
        # The middle branch is brought over later. The top one was merged into it before, so it comes along.
        last = self.world.pull(self.history.git("rev-parse", "two"), self.history.merge("two"))
        report = self.world.report()
        self.assertEqual([pull(report, number)["delivery"] for number in (one, two, three, last)], ["ON_BASE"] * 4)

    def test_an_open_stack_is_open(self) -> None:
        heads = self.stack("one", "two")
        self.world.pull(heads["one"], state="open")
        self.world.pull(heads["two"], state="open", base="one", issue=2)
        self.world.checks[heads["two"]] = "FAILED"
        report = self.world.report()
        self.assertEqual([item["delivery"] for item in report["pulls"]], ["OPEN", "OPEN"])
        self.assertEqual((codes(report), report["classes"]["open_work"]), ({("open_checks_failed", "4")}, [1, 2]))

    def test_a_squash_onto_main_is_on_main(self) -> None:
        head = self.history.branch("work", ("a.txt", "1"), ("a.txt", "2"), ("b.txt", "1"))
        number = self.world.pull(head, self.history.squash("work"))
        self.assertNotIn(head, Repository(self.history.root).ancestors("main"))
        self.assertEqual(pull(self.world.report(), number)["delivery"], "ON_BASE")

    def squashed_stack(self) -> tuple[int, int]:
        heads = self.stack("parent", "child")
        child = self.world.pull(heads["child"], self.history.merge("child", into="parent"), base="parent", issue=2)
        self.world.merged("between", ("between.txt", "1"))  # main moves on before the squash.
        return child, self.world.pull(self.history.git("rev-parse", "parent"), self.history.squash("parent"))

    def test_a_child_merged_before_its_parent_was_squashed_is_carried(self) -> None:
        child, parent = self.squashed_stack()
        report = self.world.report()
        self.assertEqual((pull(report, child)["delivery"], pull(report, child)["by"]), ("SUPERSEDED", parent))
        self.assertEqual((report["classes"]["superseded"], report["classes"]["merged"], report["problems"]), ([child], [1, 2], []))

    def test_what_is_on_main_by_itself_is_not_called_carried(self) -> None:
        self.history.branch("parent", ("parent.txt", "1"))
        direct = self.world.merged("direct", ("direct.txt", "1"))
        self.history.merge("main", into="parent")
        self.world.pull(self.history.git("rev-parse", "parent"), self.history.squash("parent"))
        self.assertIsNone(self.world.snapshot(plan())["payload"]["pulls"][0]["carried_by"])
        self.assertEqual(pull(self.world.report(), direct)["delivery"], "ON_BASE")

    def test_a_child_merged_after_its_parent_was_squashed_is_lost(self) -> None:
        heads = self.stack("parent", "child")
        self.world.pull(heads["parent"], self.history.squash("parent"))
        child = self.world.pull(heads["child"], self.history.merge("child", into="parent"), base="parent", issue=2)
        report = self.world.report()
        self.assertEqual((pull(report, child)["delivery"], pull(report, child)["by"]), ("NOT_ON_BASE", None))

    def test_a_squash_that_was_edited_carries_nothing(self) -> None:
        heads = self.stack("parent", "child")
        child = self.world.pull(heads["child"], self.history.merge("child", into="parent"), base="parent", issue=2)
        self.history.git("merge", "-q", "--squash", "parent")
        parent = self.world.pull(self.history.git("rev-parse", "parent"), self.history.commit("child.txt", "changed while merging"))
        report = self.world.report()
        self.assertEqual((pull(report, parent)["delivery"], pull(report, child)["delivery"]), ("ON_BASE", "NOT_ON_BASE"))

    def test_an_acceptance_from_before_the_squash_does_not_cover_the_child(self) -> None:
        before = self.history.head()
        self.squashed_stack()
        claim = {"issue": 2, "commit": before, "record": digest("a"), "expires_at": LATER}
        self.assertEqual(issue(self.world.report(acceptances=[claim]), 2)["acceptance"], "OUTDATED")
        claim["commit"] = self.history.head()
        self.assertEqual(issue(self.world.report(acceptances=[claim]), 2)["acceptance"], "CLAIMED")


class Classes(Case):
    def test_the_nine_classes_are_told_apart(self) -> None:
        self.world = Programme(issues=6)
        self.addCleanup(self.world.close)
        self.history = self.world.history
        for number, name in ((2, "two"), (3, "three"), (4, "four"), (5, "five")):
            self.world.merged(name, (f"{name}.txt", "1"), issue=number)
        self.world.pull(self.history.branch("six", ("six.txt", "1")), state="open", issue=6)
        rows = {
            1: {}, 2: {"implementation": "partial", "waits_for": ["engineering"]},
            3: {"implementation": "prepared", "waits_for": ["decision"], "decisions": [1], "real_evidence": "A real run"},
            4: {"implementation": "prepared", "waits_for": ["review"], "real_evidence": "A real run"}, 5: {"implementation": "prepared", "decisions": [1]}, 6: {"waits_for": ["decision"]},
        }
        payload = copy(plan(decisions=[(1, "open"), (2, "decided")])["payload"])
        payload["issues"] = [entry(number, **changes) for number, changes in rows.items()]
        written = seal_plan(payload)
        claim = {"issue": 4, "commit": self.history.head(), "record": digest("a"), "expires_at": LATER}
        report = self.world.report(written, acceptances=[claim])
        self.assertEqual(report["classes"], {
            "open_work": [1, 2, 6], "merged": [2, 3, 4, 5], "partial": [2], "superseded": [], "synthetic_tests_passed": [2, 3, 4, 5],
            "acceptance_evidence_missing": [3], "acceptance_claimed": [4], "owner_decision": [3, 5, 6], "qualified": [],
        })
        self.assertEqual([(item["decision"], item["issues"]) for item in report["decisions"]], [(1, [3, 5]), (2, [])])
        self.assertEqual(report["problems"], [])
        text = render(build(self.world.snapshot(written), written), written, "synthetic/programme")
        self.assertIn("| Qualified for this commit | 0 | – |", text)
        self.assertIn("Not yet observed: A real run", text)
        two, five = (f"[#{number}](https://github.com/synthetic/programme/issues/{number})" for number in (2, 5))
        self.assertIn(f"| Tests pass, **on invented data** | 4 | All but {two.replace('2', '1')}, {five.replace('5', '6')} |", text)
        self.world.checks[self.history.head()] = "FAILED"
        self.assertEqual(self.world.report(written)["classes"]["synthetic_tests_passed"], [])

    def test_a_plan_that_contradicts_itself_or_the_history(self) -> None:
        report = self.world.report(plan(implementation="prepared", decisions=[(1, "decided")]))
        self.assertEqual(codes(report), {("claims_more_than_is_on_base", "1"), ("claims_more_than_is_on_base", "2")})
        payload = copy(plan(decisions=[(1, "decided")])["payload"])
        payload["issues"][0]["decisions"] = [1, 3]
        del payload["issues"][1]["implementation"]
        self.assertEqual(codes(self.world.report(seal_plan(payload))), {
            ("waits_for_a_decided_question", "1"), ("unknown_decision", "1"), ("implementation_not_stated", "2")})
        payload["decisions"] *= 2
        self.refused("duplicate_entry", seal_plan, payload)
        payload["decisions"] = [{"decision": 1, "title": "Ask someone@example.invalid", "state": "open"}]
        self.refused("private_text", seal_plan, payload)

    def test_times_that_cannot_be_right(self) -> None:
        self.refused("captured_before_base", self.world.snapshot, plan(), captured_at="2029-12-31T23:59:59Z")
        report = self.world.report(plan(as_of="2029-12-31T23:59:59Z"))
        self.assertEqual(codes(report), {("plan_older_than_base", self.history.head())})


class Evidenced(Case):
    def test_main_fails_after_green_changes(self) -> None:
        number = self.world.merged("first", ("first.txt", "1"))
        self.world.checks[self.history.head()] = "FAILED"
        report = self.world.report()
        self.assertEqual(pull(report, number)["head_checks"], "PASSED")
        self.assertEqual(issue(report, 1)["checks"], "FAILED")
        self.assertEqual(codes(report), {("base_checks_failed", self.history.head()), ("failed_after_merge", str(number))})
        self.world.merged("repair", ("repair.txt", "1"))
        self.assertEqual(self.world.report()["problems"], [])

    def test_missing_or_running_checks_never_pass(self) -> None:
        self.world.merged("first", ("first.txt", "1"))
        for state in ("UNKNOWN", "PENDING"):
            self.world.checks[self.history.head()] = state
            self.assertEqual(issue(self.world.report(), 1)["checks"], state)

    def claim(self, commit: str, expires: str = LATER, number: int = 1) -> dict[str, Any]:
        return {"issue": number, "commit": commit, "record": digest("a"), "expires_at": expires}

    def test_an_acceptance_is_a_claim_until_the_work_changes(self) -> None:
        self.world.merged("first", ("first.txt", "1"))
        seen = self.history.head()
        self.assertEqual(issue(self.world.report(acceptances=[self.claim(seen)]), 1)["acceptance"], "CLAIMED")
        self.world.merged("other", ("other.txt", "1"), issue=2)
        self.assertEqual(issue(self.world.report(acceptances=[self.claim(seen)]), 1)["acceptance"], "CLAIMED")
        self.world.merged("second", ("second.txt", "1"))
        report = self.world.report(acceptances=[self.claim(seen)])
        self.assertEqual(issue(report, 1)["acceptance"], "OUTDATED")
        self.assertIn(("acceptance_outdated", "1"), codes(report))

    def test_expired_foreign_and_misplaced_acceptances(self) -> None:
        self.world.merged("first", ("first.txt", "1"))
        aside = self.history.branch("aside", ("aside.txt", "1"))
        for claim in (self.claim(self.history.head(), EARLIER), self.claim(self.history.head(), NOW), self.claim(aside)):
            self.assertEqual(issue(self.world.report(acceptances=[claim]), 1)["acceptance"], "OUTDATED")
        report = self.world.report(acceptances=[self.claim(self.history.head(), number=99)])
        self.assertIn(("claim_for_unknown_issue", "99"), codes(report))

    def test_closing_an_issue_accepts_nothing(self) -> None:
        self.world.merged("first", ("first.txt", "1"))
        self.world.issues[0]["state"] = "closed"
        report = self.world.report()
        self.assertEqual(issue(report, 1)["acceptance"], "NONE")
        self.assertEqual(codes(report), {("closed_without_acceptance", "1")})

    def test_issues_and_plan_must_match(self) -> None:
        report = self.world.report(plan((1, 7), depends_on=[8]))
        self.assertEqual(codes(report), {
            ("not_in_plan", "2"), ("not_in_export", "7"), ("unknown_dependency", "1"), ("unknown_dependency", "7"),
        })
        self.assertIsNone(issue(report, 2)["next_action"])

    def test_gaps_and_foreign_links_are_named(self) -> None:
        number = self.world.merged("first", ("first.txt", "1"))
        self.world.pulls[0].update(number=number + 1, links=[1, 77])
        report = self.world.report()
        self.assertEqual(report["coverage"], {"complete": False, "missing_numbers": [3], "unresolved_links": [4]})
        self.assertEqual(codes(report), {("missing_number", "3"), ("unresolved_link", "4")})
        self.world.pulls[0]["links"] = []
        self.assertIn(("no_linked_issue", "4"), codes(self.world.report()))

    def test_a_link_given_twice_counts_once(self) -> None:
        number = self.world.merged("first", ("first.txt", "1"))
        self.world.pulls[0]["links"] = [1, 1]
        self.assertEqual(issue(self.world.report(), 1)["pulls"]["on_base"], [number])

    def matrices(self, commit: str) -> tuple[bytes, bytes]:
        """The published results, as if measured at ``commit``."""
        records = []
        for name in ("matrix", "evidence"):
            record = json.loads(next((ROOT / "docs/verification/ci").glob(f"{name}-*.json")).read_bytes())
            record["payload"]["subject"]["commit"] = commit
            records.append(canonical(reseal(record)))
        return records[0], records[1]

    def test_switched_off_code_is_kept_apart_from_the_collector(self) -> None:
        commit = self.history.commit("src/ci_collector/code.py", "1")
        pair = self.matrices(commit)
        controls = self.world.report(controls=pair)["controls"]
        self.assertEqual(controls["exercised"], ["c01", "c03", "c06", "c07", "c08", "c12"])
        self.assertEqual(controls["prepared_only"], ["c02", "c04", "c05", "c09", "c10", "c11"])
        self.assertEqual((controls["failed"], controls["not_assessed"], controls["current"]), ([], [], True))
        self.refused("wrong_matrix", self.world.report, controls=pair[::-1])
        self.refused("wrong_matrix", self.world.report, controls=(canonical(note()), pair[1]))
        self.history.commit("src/ci_collector/README.md", "words")
        self.assertEqual(self.world.report(controls=pair)["problems"], [])
        self.history.commit("src/ci_collector/code.py", "2")
        self.assertEqual(codes(self.world.report(controls=pair)), {("control_results_outdated", commit)})

    def test_a_level_is_shown_for_its_own_commit_only(self) -> None:
        status = json.loads((ROOT / "tests/fixtures/readiness/valid/status-frozen.json").read_bytes())
        report = self.world.report(levels=[canonical(status)])
        self.assertEqual([item["current"] for item in report["levels"]], [False])
        self.assertIn("level_outdated", {code for code, _ in codes(report)})
        self.assertIn("| Qualified level | None |", self.text(levels=[canonical(status)]))
        self.assertEqual(report["classes"]["qualified"], [])
        status["payload"]["effective_level"], status["payload"]["commits"]["model"] = 1, self.history.head()
        report = self.world.report(levels=[canonical(reseal(status))])
        self.assertEqual(report["classes"]["qualified"], [f"core:{status['payload']['domain']}:l1"])
        self.refused("wrong_status", self.world.report, levels=[canonical(note())])

    def text(self, **changes: Any) -> str:
        written = plan()
        return render(build(self.world.snapshot(written, **changes), written), written, "FZKML/model")


class Inputs(Case):
    def test_moving_unknown_and_shallow_history_is_refused(self) -> None:
        self.refused("moving_reference", self.world.report, base="main")
        self.refused("moving_reference", self.world.report, base=self.history.head()[:12])
        self.refused("unknown_commit", self.world.report, base="a" * 40)
        self.world.merged("first", ("first.txt", "1"))
        with tempfile.TemporaryDirectory() as folder:
            self.history.git("clone", "-q", "--depth", "1", f"file://{self.history.root}", folder)
            self.refused("shallow_history", Repository, Path(folder))

    def test_a_replacement_must_name_known_changes(self) -> None:
        self.refused("unknown_pull", self.world.report, plan(replacements=[(3, 4)]))

    def test_plan_with_private_text_is_refused(self) -> None:
        for text in ("ask someone@example.invalid", "see https://drive.google.com/x", "key ghp_abcdefghij", "at https://example.invalid/x",
                     "http://github.com/FZKML/model-private/x", "-----BEGIN KEY-----"):
            for field in ("title", "exists", "blocker", "next_action"):
                self.refused("private_text", plan, (1,), **{field: text})
        plan((1,), next_action="See https://github.com/FZKML/model/issues/1")
        self.refused("schema_violation", plan, (1,), title="a | b")
        self.refused("schema_violation", plan, (1,), title="x" * 241)
        self.refused("unknown_field", plan, (1,), body="text")
        self.refused("duplicate_entry", plan, (1, 1))
        self.refused("duplicate_entry", plan, (1,), [(1, 2), (1, 3)])
        self.refused("schema_violation", seal_plan, {"issues": [entry(1)]})

    def test_a_snapshot_belongs_to_its_plan(self) -> None:
        snapshot = self.world.snapshot(plan())
        self.refused("plan_changed", build, snapshot, plan(title="Another title"))
        self.refused("wrong_input", build, plan(), plan())
        changed = copy(snapshot)
        changed["payload"]["base"]["checks"] = "FAILED"
        self.refused("digest_mismatch", build, changed, plan())


class Exports(ContractTest):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.write("issues-1", [self.issue(1), self.issue(2, is_pull=True)])
        self.write("pulls-1", [self.pull(2)])
        self.write("checks", [{"commit": "a" * 40, "conclusions": ["success", "success"]}])
        self.write("conflicts", [])

    def write(self, name: str, value: Any) -> None:
        (self.folder / f"{name}.json").write_text(json.dumps(value))

    def issue(self, number: int, **changes: Any) -> dict[str, Any]:
        return {"number": number, "state": "open", "is_pull": False, **changes}

    def pull(self, number: int, **changes: Any) -> dict[str, Any]:
        return {"number": number, "state": "open", "merged": False, "base": "main", "head": "a" * 40, "merge_commit": None, "links": [1],
                **changes}

    def test_complete_export(self) -> None:
        found = read_exports(self.folder)
        self.assertEqual(([item["number"] for item in found["issues"]], found["checks"]), ([1], {"a" * 40: "PASSED"}))

    def test_partial_pages_are_refused(self) -> None:
        full = [self.issue(number) for number in range(3, 103)]
        self.write("issues-2", full)
        self.refused("incomplete_pages", read_exports, self.folder)  # The first page is not full.
        self.write("issues-1", full)
        (self.folder / "issues-2.json").unlink()
        self.refused("incomplete_pages", read_exports, self.folder)  # A second page may exist.
        self.write("issues-3", [])
        self.refused("incomplete_pages", read_exports, self.folder)  # The second page is missing.
        self.write("issues-2", [self.issue(1), self.issue(2, is_pull=True)])
        (self.folder / "issues-3.json").unlink()
        self.assertEqual(len(read_exports(self.folder)["issues"]), 101)
        (self.folder / "pulls-1.json").unlink()
        self.refused("incomplete_pages", read_exports, self.folder)

    def test_titles_and_bodies_have_no_place(self) -> None:
        for extra in ({"title": "x"}, {"body": "x"}, {"user": "x"}):
            self.write("issues-1", [self.issue(1, **extra), self.issue(2, is_pull=True)])
            self.refused("unknown_field", read_exports, self.folder)

    def test_lists_that_disagree_or_repeat(self) -> None:
        self.write("pulls-1", [self.pull(3)])
        self.refused("inconsistent_export", read_exports, self.folder)
        self.write("pulls-1", [self.pull(2), self.pull(2)])
        self.refused("duplicate_entry", read_exports, self.folder)
        self.write("pulls-1", [{**self.pull(2), "number": "2"}])
        self.refused("schema_violation", read_exports, self.folder)

    def test_only_success_everywhere_passes(self) -> None:
        for conclusions, expected in (
            ([], "UNKNOWN"), (["success", None], "PENDING"), (["success", "failure"], "FAILED"), ([None, "failure"], "FAILED"),
            (["cancelled", "success"], "UNKNOWN"), (["skipped"], "UNKNOWN"), (["timed_out"], "FAILED"), ("success", "UNKNOWN"),
        ):
            self.write("checks", [{"commit": "a" * 40, "conclusions": conclusions}])
            self.assertEqual(read_exports(self.folder)["checks"]["a" * 40], expected, conclusions)

    def test_the_exporter_only_reads(self) -> None:
        script = (ROOT / "src/programme_status/export.sh").read_text()
        calls = [line for line in script.splitlines() if "gh " in line]
        self.assertTrue(calls and all("gh api " in line for line in calls))
        # Any of these would make it something other than a GET.
        self.assertEqual([line for line in calls if re.search(r"\s(?:-X|--method|-[fF]|--(?:raw-)?field|--input)\b", line)], [])


class Command(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.merged("first", ("first.txt", "1"))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "status"
        self.exports = Path(folder.name) / "exports"
        self.folder.mkdir()
        self.exports.mkdir()
        (self.folder / "plan.json").write_bytes(canonical(plan()["payload"]))
        numbers = {item["number"] for item in self.world.pulls}
        pages = {
            "issues-1": [*self.world.issues, *({"number": number, "state": "closed", "is_pull": True} for number in numbers)],
            "pulls-1": self.world.pulls, "conflicts": [],
            "checks": [{"commit": self.history.head(), "conclusions": ["success"]}],
        }
        for name, value in pages.items():
            (self.exports / f"{name}.json").write_text(json.dumps(value))

    def run_it(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = main([*arguments, "--folder", str(self.folder), "--root", str(self.history.root)])
        return code, output.getvalue()

    def capture(self) -> tuple[int, str]:
        return self.run_it("capture", "--exports", str(self.exports), "--base", self.history.head(), "--at", NOW)

    def test_capture_then_check(self) -> None:
        self.assertEqual(self.capture()[0], 0)
        self.assertEqual(self.run_it("--check", "--base", self.history.head())[0], 0)
        first = {path.name: path.read_bytes() for path in [*self.folder.iterdir(), self.folder.parent / "status.md"]}
        self.assertEqual(self.run_it("write")[0], 0)
        self.assertEqual({path.name: path.read_bytes() for path in [*self.folder.iterdir(), self.folder.parent / "status.md"]}, first)

    def test_an_old_snapshot_is_never_replaced(self) -> None:
        self.capture()
        self.assertEqual(self.capture(), (2, "REFUSED snapshot_exists\n"))

    def test_a_changed_plan_gets_a_second_snapshot_of_the_same_commit(self) -> None:
        self.capture()
        first = {path: path.read_bytes() for path in self.folder.glob("*-*.json")}
        changed = json.loads((self.folder / "plan.json").read_bytes())
        changed["issues"][0]["next_action"] = "Something else"
        (self.folder / "plan.json").write_bytes(canonical(changed))
        self.assertEqual(self.run_it("write"), (2, "REFUSED plan_changed\n"))
        self.assertEqual(self.capture(), (2, "REFUSED snapshot_exists\n"))
        later = NOW.replace("2030-01-02", "2030-01-03")
        self.assertNotEqual(later, NOW)
        for number, at in ((2, later), (3, later.replace("2030-01-03", "2030-01-04"))):
            base = self.history.head()
            code, output = self.run_it("capture", "--exports", str(self.exports), "--base", base, "--at", at)
            self.assertEqual((code, f"report-{base[:7]}-{number}.json" in output), (0, True), output)
            self.assertEqual(self.run_it("--check", "--base", base)[0], 0)
            self.assertIn("Something else", (self.folder.parent / "status.md").read_text())
            # An earlier time would be written and then never shown.
            self.assertEqual(self.capture(), (2, "REFUSED snapshot_exists\n"))
        self.assertEqual({path: path.read_bytes() for path in first}, first)
        (self.folder / f"snapshot-{base[:7]}.json").unlink()
        self.assertEqual(self.run_it("capture", "--exports", str(self.exports), "--base", base, "--at", NOW.replace("2030-01-02", "2030-01-05")),
                         (2, "REFUSED snapshot_exists\n"))

    def test_check_finds_edits_staleness_and_rewritten_history(self) -> None:
        self.capture()
        code, output = self.run_it("--check", "--base", "a" * 40)
        self.assertEqual((code, "stale" in output), (1, True))
        page = self.folder.parent / "status.md"
        page.write_text(page.read_text().replace("None", "L5"))
        code, output = self.run_it("--check")
        self.assertEqual((code, "status.md: differs" in output), (1, True))
        self.run_it("write")
        path = next(self.folder.glob("snapshot-*.json"))
        record = json.loads(path.read_bytes())
        record["payload"]["pulls"][0]["on_base"] = False
        path.write_bytes(canonical(reseal(record)))
        self.run_it("write")
        code, output = self.run_it("--check")
        self.assertEqual((code, "pull request 3: history disagrees" in output), (1, True))

    def test_check_finds_what_time_made_wrong(self) -> None:
        claims = self.folder.parent / "claims.json"
        claims.write_text(json.dumps([{"issue": 1, "commit": self.history.head(), "record": digest("a"), "expires_at": "2030-01-05T00:00:00Z"}]))
        self.assertEqual(self.run_it("capture", "--exports", str(self.exports), "--base", self.history.head(), "--at", NOW, "--acceptances", str(claims))[0], 0)
        self.assertEqual(self.run_it("--check", "--now", NOW)[0], 0)
        for now, extra, words in (
            ("2030-01-05T00:00:00Z", (), ["issue 1: its acceptance has expired since"]),
            ("2030-01-20T00:00:00Z", (), ["stale: the snapshot is 17 days old", "issue 1: its acceptance has expired since"]),
            ("2030-01-20T00:00:00Z", ("--max-age", "30"), ["issue 1: its acceptance has expired since"]),
            ("2030-01-01T00:00:00Z", (), ["the snapshot is from the future"]),
        ):
            code, output = self.run_it("--check", "--now", now, *extra)
            self.assertEqual((code, json.loads(output)["problems"]), (1, words))

    def test_check_repeats_every_proof(self) -> None:
        self.capture()
        path = next(self.folder.glob("snapshot-*.json"))
        for name, change in (("replacement", {"replacement": {"by": 9, "proven": True}}), ("squashed branch", {"carried_by": 3}), ("squashed branch", {"carried_by": 9})):
            record = json.loads(path.read_bytes())
            record["payload"]["pulls"][0].update({"on_base": True, "replacement": None, "carried_by": None, **change})
            path.write_bytes(canonical(reseal(record)))
            self.run_it("write")
            code, output = self.run_it("--check")
            self.assertEqual((code, f"pull request 3: its {name} is not proven here" in output), (1, True), output)

    def test_without_the_history_the_check_says_so(self) -> None:
        self.capture()
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(problems(self.folder, Path(folder)), ["history not checked: git_failed"])

    def test_refusals_name_a_code_only(self) -> None:
        self.assertEqual(self.run_it("write"), (2, "REFUSED no_snapshot\n"))
        (self.exports / "checks.json").unlink()
        self.assertEqual(self.capture(), (2, "REFUSED unreadable_file\n"))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            main(["write", "--check"])


class Size(ContractTest):
    def test_a_thousand_entries(self) -> None:
        """500 issues and 500 pull requests: small enough to store, and quick."""
        world = Programme(500)
        self.addCleanup(world.close)
        commit = world.history.head()
        for _ in range(500):
            world.pull(commit, commit, issue=len(world.pulls) + 1)
        written = plan(range(1, 501), blocker="b" * 120, next_action="n" * 120)
        start = time.monotonic()
        snapshot = world.snapshot(written)
        report = build(snapshot, written)
        text = render(report, written, "FZKML/model")
        self.assertLess(time.monotonic() - start, 20)
        self.assertEqual((len(report["payload"]["issues"]), len(report["payload"]["pulls"])), (500, 500))
        self.assertEqual(canonical(build(snapshot, written)), canonical(report))
        self.assertEqual(text.count("nnn (independent reviewer)"), 500)


class Published(ContractTest):
    """The committed status. Nothing here needs history, which CI does not fetch."""

    def load(self, name: str) -> Record:
        path = max(FOLDER.glob(f"{name}-*.json"), key=lambda item: json.loads(item.read_bytes())["envelope"]["created_at"])
        return verify(json.loads(path.read_bytes()))

    def test_files_match_their_snapshot_and_plan(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            shutil.copytree(FOLDER, Path(folder) / "status")
            shutil.copy(FOLDER.parent / "status.md", folder)
            self.assertEqual(problems(Path(folder) / "status", Path(folder)), ["history not checked: git_failed"])

    def test_all_original_issues_and_the_lost_change(self) -> None:
        report = self.load("report")["payload"]
        self.assertEqual([item["issue"] for item in report["issues"] if item["original"]], list(range(1, 44)))
        self.assertEqual((pull(report, 123)["delivery"], pull(report, 123)["by"]), ("SUPERSEDED", 137))
        self.assertEqual(pull(report, 137)["delivery"], "ON_BASE")

    def test_the_plan_numbers_decisions_as_their_page_does(self) -> None:
        written = json.loads((FOLDER / "plan.json").read_bytes())
        headings = re.findall(r"^## (\d+)\.", (FOLDER.parent / "decisions.md").read_text(), re.MULTILINE)
        self.assertEqual([item["decision"] for item in written["decisions"]], [int(number) for number in headings])

    def test_every_snapshot_stays_readable(self) -> None:
        for path in FOLDER.glob("snapshot-*.json"):
            self.assertIn(verify(json.loads(path.read_bytes()))["payload"]["base"]["commit"][:7], path.name)


if __name__ == "__main__":
    unittest.main()
