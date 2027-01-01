"""Offline engineering queries: joins, citations, abstention, rights and staleness (#144)."""

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import Any
from unittest.mock import patch

from engineering_support import (
    CANARY,
    CORE,
    OS,
    SUM,
    TOTAL,
    Asker,
    ListedWorld,
    Quick,
    data,
    findings,
    items,
    lines_of,
    misquoted,
    outcome,
    put,
    request,
)
from support import ContractTest, copy, reseal

import claim_graph
from engineering_query import World, answers, checked, resolve
from engineering_query.__main__ import _plain
from engineering_query.bench import measure
from engineering_query.demo import QUESTIONS, REPLAY, WORLD, replay
from engineering_query.workspace import KEPT_VIEWS, Claims
from fzkml_common import ContractError, canonical, load, sha256
from repo_index.source import object_id
from retrieval import Access

ROOT = Path(__file__).parents[1]
CLAIM = "claim:sum-refuses-overflow"


class Case(ContractTest):
    desk: Asker

    @classmethod
    def setUpClass(cls) -> None:
        cls.desk = Asker()


class QuickCase(ContractTest):
    """What an answer contains, without the rights engine. See ``ListedWorld``."""

    desk: Asker

    @classmethod
    def setUpClass(cls) -> None:
        cls.desk = Quick()


class Definitions(Case):
    def test_one_symbol_with_its_exact_lines(self) -> None:
        answer = self.desk.ask("definition", SUM)
        self.assertEqual(outcome(answer), ("answered", "answered"))
        [item] = answer["payload"]["items"]
        self.assertEqual(item["text"].split("\n")[0], "pub fn checked_sum(a: u64, b: u64) -> Option<u64> {")
        self.assertEqual((item["citation"]["path"], item["citation"]["span"]), ("src/lib.rs", [5, 7]))
        self.assertEqual(item["citation"]["commit"], self.desk.world.commits[CORE, "r1"])
        self.assertEqual(answer["envelope"]["decision"]["outcome"], "NOT_APPLICABLE")

    def test_same_name_in_core_and_os(self) -> None:
        answer = self.desk.ask("definition", "checked_sum")
        self.assertEqual(outcome(answer), ("abstained", "ambiguous_symbol"))
        self.assertEqual(answer["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual({item["citation"]["repository"] for item in answer["payload"]["items"]}, {CORE, OS})
        self.assertTrue(all(item["text"] is None for item in answer["payload"]["items"]))
        here = self.desk.ask("definition", "checked_sum", repositories=self.desk.alone())
        self.assertEqual(here["payload"]["symbol"], SUM)

    def test_a_trait_method_and_its_implementation(self) -> None:
        answer = self.desk.ask("definition", "apply")
        self.assertEqual(outcome(answer), ("abstained", "ambiguous_symbol"))
        one = self.desk.ask("definition", f"{CORE}#item:calc::round::<Half as Rounds>::apply")
        self.assertEqual(outcome(one)[0], "answered")

    def test_conditional_code_says_so(self) -> None:
        answer = self.desk.ask("definition", "quick_total")
        self.assertEqual(answer["payload"]["items"][0]["status"], "inactive")
        self.assertIn("conditional_code", findings(self.desk.ask("gaps", "quick_total")))

    def test_unknown_things_abstain_alike(self) -> None:
        pins = self.desk.alone()
        reasons = {
            outcome(self.desk.ask("definition", "no_such_symbol")),
            outcome(self.desk.ask("definition", f"{CANARY}_budget")),
            outcome(self.desk.ask("definition", SUM, repositories=[pins[0] | {"commit": "0" * 40}])),
            outcome(self.desk.ask("definition", SUM, repositories=[pins[0] | {"id": "example.invalid/a/b"}])),
        }
        self.assertEqual(reasons, {("abstained", "no_readable_answer")})


class Relations(QuickCase):
    def test_callers_and_tests_with_their_reasons(self) -> None:
        answer = self.desk.ask("affected", SUM)
        self.assertEqual(set(items(answer, "test")), {
            "item:calc[test sum]::sum_refuses_overflow", "item:calc[test sum]::total_adds_all"})
        self.assertEqual(items(answer, "test")["item:calc[test sum]::sum_refuses_overflow"]["notes"], ["asserts"])
        callers = items(answer, "caller")
        self.assertEqual(callers["item:calc::quick_total"]["about"], TOTAL)
        self.assertEqual(callers["item:calc::total"]["about"], SUM)
        # The OS pins this revision of Core and uses it.
        self.assertEqual(callers["item:kernel::frames::frames_needed"]["citation"]["repository"], OS)
        self.assertNotIn("cross_repository_use_not_resolved", findings(answer))

    def test_rule_with_its_places(self) -> None:
        answer = self.desk.ask("specifications", "half_even")
        rule = items(answer, "rule")["numeric:spec/rounding"]
        # Nothing states the rule as a reference or a constraint, so the trace is not complete.
        self.assertEqual(rule["status"], "unknown")
        self.assertEqual(rule["notes"], ["constraint_not_found", "reference_not_found"])
        self.assertEqual({k: v["status"] for k, v in items(answer, "rule_place").items()}, {
            "numeric:host/rounding": "same_value", "numeric:test/half": "tests"})

    def test_document_that_names_the_symbol_or_only_its_file(self) -> None:
        named = items(self.desk.ask("specifications", SUM), "specification")
        self.assertEqual(named["Overflow"]["notes"], ["names_the_symbol"])
        only = items(self.desk.ask("specifications", TOTAL), "specification")
        self.assertEqual(only["Overflow"]["notes"], ["names_the_file_only"])

    def test_nothing_found_is_not_an_answer(self) -> None:
        # The boot document says "banner", but one common word is not taken for a name.
        self.assertEqual(outcome(self.desk.ask("specifications", "banner")), ("abstained", "no_evidence_found"))
        self.assertEqual(outcome(self.desk.ask("affected", "frames_needed")), ("abstained", "no_evidence_found"))

    def test_pin_to_another_revision(self) -> None:
        for core, status in (("r1", "pinned_here"), ("r2", "pinned_elsewhere")):
            with self.subTest(core):
                answer = self.desk.ask("dependencies", "frames_needed", core)
                self.assertEqual(items(answer, "dependency")["calc"]["status"], status)
                self.assertEqual("cross_repository_version_mismatch" in findings(answer), core == "r2")

    def test_a_dependency_without_a_full_commit_is_not_pinned(self) -> None:
        def loosen(world: Any) -> None:
            lines = lines_of(world, "Cargo.toml", repository=OS)
            put(world, "Cargo.toml", [line.split(", rev")[0] + ', branch = "main" }' if "rev" in line else line
                                      for line in lines], repository=OS)

        answer = Quick(loosen).ask("dependencies", "frames_needed")
        self.assertEqual(items(answer, "dependency")["calc"]["status"], "not_pinned")

    def test_method_matched_by_name_is_counted_not_cited(self) -> None:
        def call(world: Any) -> None:
            put(world, "src/user.rs", ["pub fn user(x: &dyn Anything) -> i64 {", "    x.apply(1)", "}"])
            put(world, "src/lib.rs", ["pub mod user;", *lines_of(world, "src/lib.rs")])
            world["grants"][0]["paths"].append("src/user.rs")

        desk = Quick(call)
        answer = desk.ask("affected", f"{CORE}#item:calc::round::Rounds::apply")
        self.assertNotIn("item:calc::user::user", items(answer, "caller"))
        self.assertIn("matched_by_name_only", findings(answer))
        used = desk.ask("dependencies", "calc::user::user")
        self.assertEqual((items(used, "dependency"), findings(used)), ({}, {"matched_by_name_only"}))
        self.assertIn("matched_by_name_only", findings(desk.ask("gaps", f"{CORE}#item:calc::round::Rounds::apply")))
        self.assertNotIn("matched_by_name_only", findings(desk.ask("gaps", SUM)))


def pinned(change: Any) -> Any:
    """Change Core, then let the OS pin the commit that results."""
    def both(world: Any) -> None:
        change(world)
        commit = ListedWorld(copy(world)).commits[CORE, "r1"]
        lines = [re.sub(r'rev = "\w+"', f'rev = "{commit}"', line) for line in lines_of(world, "Cargo.toml", repository=OS)]
        put(world, "Cargo.toml", lines, repository=OS)
    return both


class Across(QuickCase):
    """Uses of Core by the OS. An answer may only follow the commit that the OS pins."""

    USER = "item:kernel::frames::frames_needed"

    def test_what_the_other_repository_provides(self) -> None:
        answer = self.desk.ask("dependencies", "frames_needed")
        found = items(answer, "dependency")["item:calc::total"]
        self.assertEqual((found["citation"]["repository"], found["status"]), (CORE, "resolved"))
        self.assertEqual(found["notes"], ["other_repository", "references"])
        self.assertEqual(findings(answer), set())
        self.assertEqual(misquoted(answer, data()), [])

        self.assertNotIn("item:calc::total", items(self.desk.ask("dependencies", "banner"), "dependency"))

    def test_a_target_that_may_not_be_compiled(self) -> None:
        def fast(world: Any) -> None:
            put(world, "src/frames.rs", ["pub fn frames_needed() { calc::quick_total(&[1]); }"], repository=OS)

        answer = Quick(fast).ask("dependencies", "frames_needed")
        self.assertIn("target_not_known_active", items(answer, "dependency")["item:calc::quick_total"]["notes"])

    def test_users_there_are_found_through_what_rests_on_the_symbol(self) -> None:
        def more(world: Any) -> None:
            put(world, "src/frames.rs", [*lines_of(world, "src/frames.rs", repository=OS),
                                         "pub fn reserve() -> Option<u64> { frames_needed(&[1]) }",
                                         "#[test]", "fn fits() { assert!(reserve().is_some()); }"], repository=OS)

        answer = Quick(more).ask("affected", SUM)
        callers, tests = items(answer, "caller"), items(answer, "test")
        self.assertEqual(callers[self.USER]["about"], TOTAL)
        self.assertEqual(callers["item:kernel::frames::reserve"]["notes"], ["other_repository", "references"])
        self.assertIn("other_repository", tests["item:kernel::frames::fits"]["notes"])
        # quick_total is nobody's business there.
        self.assertNotIn(self.USER, items(Quick().ask("affected", "quick_total"), "caller"))

    def test_another_pin_gives_no_users(self) -> None:
        answer = self.desk.ask("affected", SUM, "r2")
        self.assertNotIn(self.USER, items(answer, "caller"))
        self.assertLessEqual({"cross_repository_use_not_resolved", "cross_repository_version_mismatch"}, findings(answer))

    def test_an_upgrade_names_the_users_of_the_old_commit(self) -> None:
        for symbol in (SUM, None):
            with self.subTest(symbol):
                answer = self.desk.ask("regression", symbol, "r2", "r1")
                self.assertEqual(items(answer, "caller")[self.USER]["about"], TOTAL)
                self.assertIn("cross_repository_version_mismatch", findings(answer))
                self.assertNotIn("cross_repository_use_not_resolved", findings(answer))

    def test_a_name_that_is_not_there_is_a_gap(self) -> None:
        def wrong(world: Any) -> None:
            put(world, "src/frames.rs", ["pub fn frames_needed() { calc::nothing() }"], repository=OS)

        desk = Quick(wrong)
        for asked in (("dependencies", "frames_needed"), ("affected", SUM)):
            self.assertIn("cross_repository_use_not_resolved", findings(desk.ask(*asked)))

    def test_a_lock_file_that_names_another_commit(self) -> None:
        def lock(world: Any) -> None:
            put(world, "Cargo.lock", ["version = 3", "[[package]]", 'name = "calc"', 'version = "0.1.0"',
                                      f'source = "git+https://{CORE}#{"e" * 40}"'], repository=OS)

        desk = Quick(lock)
        answer = desk.ask("dependencies", "frames_needed")
        self.assertEqual(items(answer, "dependency")["calc"]["status"], "pins_disagree")
        self.assertNotIn("item:calc::total", items(answer, "dependency"))
        self.assertNotIn(self.USER, items(desk.ask("affected", SUM), "caller"))

    def test_an_unreadable_user_leaves_no_trace(self) -> None:
        def bar(world: Any) -> None:
            next(g for g in world["grants"] if g["repository"] == OS)["paths"] = ["Cargo.toml", "src/lib.rs"]

        answer = Quick(bar).ask("affected", SUM)
        self.assertEqual(outcome(answer), ("answered", "answered"))
        self.assertNotIn("frames", str(answer))

    def test_an_unsure_first_step_stays_unsure(self) -> None:
        def twice(world: Any) -> None:
            lines = lines_of(world, "src/lib.rs")
            put(world, "src/lib.rs", [*lines, "pub use round::total;"])
            put(world, "src/round.rs", [*lines_of(world, "src/round.rs"), "pub fn total() {}"])
            put(world, "src/frames.rs", [*lines_of(world, "src/frames.rs", repository=OS),
                                         "pub fn reserve() { frames_needed(&[1]); }"], repository=OS)

        callers = items(Quick(pinned(twice)).ask("affected", TOTAL), "caller")
        self.assertEqual({callers[name]["status"] for name in (self.USER, "item:kernel::frames::reserve")}, {"ambiguous"})


class Obligations(ContractTest):
    ID = "numeric:obligation/rounding-is-total"

    def ask(self, symbol: str | None, change: Any = lambda world: None, **head: Any) -> set[str]:
        """Finding codes about the duty, where the operator registered it differently at the head."""
        desk = Quick(change)
        if head:
            space, commit = desk.world.workspace, desk.world.commits[CORE, "r2"]
            found = space.get(CORE, commit)
            assert found is not None
            [duty] = found.specs.obligations
            space.withdraw(CORE, commit)
            space.add(replace(found, specs=replace(found.specs, obligations=(replace(duty, **head),))))
        rows = desk.ask("changes", symbol, "r2", "r1")["payload"]["findings"]
        return {row["code"] for row in rows if row["subject"] == self.ID}

    @staticmethod
    def unmet(world: Any) -> None:
        world["repositories"][0]["obligations"][0]["discharged"] = []

    def test_a_dropped_dependency_is_named(self) -> None:
        for symbol in (None, "ties_even"):
            with self.subTest(symbol):
                self.assertIn("obligation_dependency_dropped", self.ask(symbol, self.unmet, depends=("rounding",)))
        self.assertEqual(self.ask(SUM, self.unmet, depends=("rounding",)), set())
        self.assertIn("obligation_reworded", self.ask(None, self.unmet, statement="Some inputs are rounded."))

    def test_nothing_is_said_of_a_duty_that_stayed(self) -> None:
        self.assertFalse(self.ask(None, self.unmet) & {"obligation_change_not_judged", "obligation_dependency_dropped"})

    def test_what_may_only_be_hidden_is_not_called_a_change(self) -> None:
        # The test that met the duty is gone at the head, or hidden there. This caller cannot tell.
        def elsewhere(world: Any) -> None:
            """The rule that the duty rests on stands in a file that the head does not have."""
            self.unmet(world)
            put(world, "docs/range.txt", ["range -8 to 8"])
            put(world, "docs/range.txt", None, "r2")
            world["grants"][0]["paths"].append("docs/range.txt")
            rule = next(r for r in world["repositories"][0]["rules"] if r["about"] == "range")
            rule.update(path="docs/range.txt", pattern="range (-?\\d+) to (-?\\d+)")

        for change in (lambda world: None, elsewhere):
            codes = self.ask(None, change)
            self.assertIn("obligation_change_not_judged", codes)
            self.assertFalse(codes & {"obligation_discharge_dropped", "obligation_dependency_dropped"})


class Evidence(Case):
    def test_supported(self) -> None:
        answer = self.desk.ask("evidence", CLAIM)
        self.assertEqual(outcome(answer)[0], "answered")
        self.assertEqual(items(answer, "claim")[CLAIM]["status"], "supported")
        self.assertEqual({k: v["status"] for k, v in items(answer, "evidence").items()},
                         {"run:sum-cases": "counts", "run:sum-cases-again": "reruns"})
        self.assertIn("Two inputs only.", answer["payload"]["limitations"])
        self.assertTrue(any("independent review" in text for text in answer["payload"]["limitations"]))

    def test_a_statement_supports_nothing(self) -> None:
        answer = self.desk.ask("evidence", "claim:sum-hides-inputs")
        self.assertEqual(outcome(answer), ("abstained", "claim_not_supported"))
        self.assertEqual(items(answer, "evidence")["source:adder-note"]["status"], "method_insufficient")

    def test_contradiction_shows_both_sides(self) -> None:
        answer = self.desk.ask("evidence", "half_even")
        self.assertEqual(outcome(answer), ("abstained", "claim_contradicted"))
        self.assertEqual({k: v["status"] for k, v in items(answer, "evidence").items()},
                         {"run:half-even-cases": "counts", "run:half-even-other-cases": "conflicting_evidence"})

    def test_opposing_claim(self) -> None:
        def oppose(world: Any) -> None:
            claims = world["repositories"][0]["claims"]
            other = copy(claims["nodes"][3]) | {"id": "source:doubt"}
            other["scope"] = copy(claims["nodes"][0]["scope"])
            claims["nodes"].append(other)
            claims["edges"].append({"relation": "contradicts", "from": "source:doubt", "to": CLAIM, "seen_at": "r1"})

        answer = Asker(oppose).ask("evidence", CLAIM)
        self.assertEqual(outcome(answer), ("abstained", "claim_contradicted"))
        self.assertEqual(items(answer, "counter_evidence")["source:doubt"]["status"], "contradicts")

    def test_support_ends_when_the_code_changes(self) -> None:
        answer = self.desk.ask("evidence", CLAIM, "r2")
        self.assertEqual(outcome(answer), ("abstained", "claim_not_supported"))
        self.assertEqual({k: v["status"] for k, v in items(answer, "dependency").items()},
                         {"code:checked-sum": "changed", "spec:overflow": "current"})

    def test_revoked_evidence(self) -> None:
        desk = Asker()
        asked = request(desk.world, "evidence", CLAIM, "r1")
        earlier = desk.world.engine.ask(desk.access, asked, desk.world.now)
        desk.world.store.revoke("worker:agent")
        desk.access = desk.world.access()
        answer = desk.ask("evidence", CLAIM)
        self.assertEqual(items(answer, "evidence")["run:sum-cases"]["status"], "evidence_withdrawn")
        self.assertEqual(outcome(answer), ("abstained", "claim_not_supported"))
        self.refused("stale_answer", desk.world.engine.check, desk.access, asked, earlier, desk.world.now)

    def test_support_with_an_unreadable_side_is_none(self) -> None:
        """The failed run is written in a file this caller may not read."""
        def hide(world: Any) -> None:
            put(world, "claims/private.json", ['{"id": "run:half-even-other-cases"}'])
            row = world["repositories"][0]["claims"]["nodes"][-1]
            self.assertEqual(row["id"], "run:half-even-other-cases")
            row["place"]["path"] = "claims/private.json"

        answer = Asker(hide).ask("evidence", "half_even")
        self.assertEqual(outcome(answer), ("abstained", "claim_not_supported"))
        self.assertIn("evidence_missing", items(answer, "claim")["claim:half-even-is-exact"]["notes"])
        self.assertNotIn(b"other-cases", canonical(answer))
        self.assertNotIn(b"private", canonical(answer))


class Changes(QuickCase):
    def test_rename_is_followed(self) -> None:
        for name in ("half_even", "ties_even"):
            with self.subTest(name):
                answer = self.desk.ask("changes", name, "r2", "r1")
                [before], [after] = items(answer, "before").values(), items(answer, "after").values()
                self.assertEqual((before["status"], after["status"]), ("renamed", "renamed"))
                self.assertEqual((before["about"], after["about"]), (after["subject"], before["subject"]))
                commits = [item["citation"]["commit"] for item in (before, after)]
                self.assertEqual(commits, [self.desk.world.commits[CORE, name] for name in ("r1", "r2")])

    def test_moved_and_deleted(self) -> None:
        def move(world: Any) -> None:
            lines = lines_of(world, "src/round.rs", "r2")
            put(world, "src/round.rs", lines[:14], "r2")
            put(world, "src/mode.rs", lines[14:], "r2")
            put(world, "src/lib.rs", ["pub mod mode;", *lines_of(world, "src/lib.rs", "r2")], "r2")
            put(world, "tests/sum.rs", None, "r2")
            world["grants"][0]["paths"].append("src/mode.rs")

        desk = Quick(move)
        moved = items(desk.ask("changes", "half_even", "r2", "r1"), "after")["item:calc::mode::ties_even"]
        self.assertEqual((moved["status"], moved["citation"]["path"]), ("renamed", "src/mode.rs"))
        self.assertIn("file_moved", moved["notes"])
        gone = desk.ask("changes", "sum_refuses_overflow", "r2", "r1")
        self.assertEqual(items(gone, "before")["item:calc[test sum]::sum_refuses_overflow"]["status"], "deleted")
        self.assertEqual(items(gone, "after"), {})

    def test_rename_with_two_candidates(self) -> None:
        def twice(world: Any) -> None:
            lines = lines_of(world, "src/round.rs", "r2")
            put(world, "src/round.rs", lines + [line.replace("ties_even", "ties_again") for line in lines[14:]], "r2")

        answer = Quick(twice).ask("changes", "half_even", "r2", "r1")
        self.assertEqual(outcome(answer), ("abstained", "ambiguous_rename"))
        self.assertEqual(len(items(answer, "candidate")), 2)

    def test_whole_revision(self) -> None:
        answer = self.desk.ask("changes", None, "r2", "r1")
        states = {k: v["status"] for k, v in items(answer, "before").items()}
        self.assertEqual(states["item:calc::checked_sum"], "changed")
        self.assertEqual(states["item:calc[test round]::half_goes_to_even"], "deleted")
        self.assertNotIn("item:calc::total", states)
        self.assertEqual({k: v["status"] for k, v in items(answer, "rule").items()},
                         {"numeric:spec/range": "stale", "numeric:spec/rounding": "stale"})
        self.assertIn("contract_edited_in_place", findings(answer))

    def test_numeric_rule_that_changed_with_its_code_is_stale(self) -> None:
        rule = items(self.desk.ask("changes", "RANGE", "r2", "r1"), "rule")["numeric:spec/range"]
        self.assertEqual(rule["status"], "stale")
        self.assertLessEqual({"rule_changed", "implementation_changed"}, set(rule["notes"]))

    def test_rule_that_changed_without_its_code_is_contradicted(self) -> None:
        def undo(world: Any) -> None:
            lines = lines_of(world, "src/round.rs", "r2")
            put(world, "src/round.rs", [line.replace("(-8, 7)", "(-8, 8)") for line in lines], "r2")

        answer = Quick(undo).ask("regression", "RANGE", "r2", "r1")
        self.assertEqual(items(answer, "rule")["numeric:spec/range"]["status"], "contradicted")

    def test_no_base(self) -> None:
        self.assertEqual(outcome(self.desk.ask("changes", SUM, "r2")), ("abstained", "no_base_revision"))
        self.assertEqual(outcome(self.desk.ask("regression", None, "r2")), ("abstained", "no_base_revision"))


class Regression(QuickCase):
    def test_changed_body(self) -> None:
        answer = self.desk.ask("regression", SUM, "r2", "r1")
        self.assertIn("item:calc[test sum]::total_adds_all", items(answer, "test"))
        self.assertEqual(items(answer, "claim")[CLAIM]["status"], "insufficient")
        self.assertNotIn("no_test_found", findings(answer))

    def test_deleted_test(self) -> None:
        answer = self.desk.ask("regression", "half_even", "r2", "r1")
        lost = items(answer, "test")["item:calc[test round]::half_goes_to_even"]
        self.assertEqual((lost["status"], lost["citation"]["commit"]),
                         ("deleted", self.desk.world.commits[CORE, "r1"]))
        self.assertLessEqual({"test_removed", "no_test_found", "obligation_stale"}, findings(answer))
        self.assertEqual(items(answer, "claim")["claim:half-even-is-exact"]["status"], "contradicted")

    def test_unchanged_symbol_over_changed_code(self) -> None:
        answer = self.desk.ask("regression", TOTAL, "r2", "r1")
        self.assertEqual(items(answer, "after")["item:calc::total"]["status"], "relocated")
        self.assertIn("something_it_uses_changed", findings(answer))
        self.assertIn("item:calc[test sum]::total_adds_all", items(answer, "test"))

    def test_untouched_symbol(self) -> None:
        answer = self.desk.ask("regression", "Rounds", "r2", "r1")
        self.assertIn("no_change_found", findings(answer))
        self.assertEqual(items(answer, "caller"), {})

    def test_whole_revision_lists_removed_tests(self) -> None:
        answer = self.desk.ask("regression", None, "r2", "r1")
        self.assertEqual(items(answer, "test")["item:calc[test round]::half_goes_to_even"]["status"], "deleted")

    def test_gaps(self) -> None:
        answer = self.desk.ask("gaps", "ties_even", "r2", "r1")
        self.assertLessEqual({"no_test_found", "no_claim_found", "obligation_stale"}, findings(answer))
        self.assertEqual(items(answer, "rule")["numeric:spec/rounding"]["status"], "stale")
        self.assertLessEqual({"no_specification_found", "no_test_found"}, findings(self.desk.ask("gaps", "frames_needed")))


class Citations(Case):
    def test_every_citation_of_the_demonstration_resolves(self) -> None:
        world, count = data(), 0
        for _, question, symbol, core, base in QUESTIONS:
            answer = self.desk.ask(question, symbol, core, base)
            self.assertEqual(misquoted(answer, world), [], (question, symbol))
            count += len(answer["payload"]["items"])
        self.assertGreater(count, 40)

    def test_a_changed_citation_is_refused(self) -> None:
        answer = self.desk.ask("definition", SUM)
        good = answer["payload"]["items"][0]["citation"]
        workspace, name = self.desk.world.workspace, self.desk.world.commits[CORE, "r1"]
        revision = workspace.get(CORE, name)
        assert revision is not None
        view = workspace.view(revision, frozenset(revision.identities))
        self.assertIn("checked_add", resolve(view, good))
        for field, value in (
            ("repository", OS), ("commit", "0" * 40), ("tree", "0" * 40), ("path", "src/round.rs"),
            ("blob", "0" * 40), ("span", [5, 8]), ("span", [0, 7]), ("span", [5, 999]), ("span", [7, 5]),
            ("lines", sha256(b"")), ("path", "src/none.rs"), ("symbol", TOTAL),
        ):
            with self.subTest(field=field, value=value):
                self.refused("citation_mismatch", resolve, view, good | {field: value})

    def test_substituted_bytes_are_not_shown(self) -> None:
        desk = Asker()
        revision = desk.world.workspace.get(CORE, desk.world.commits[CORE, "r1"])
        assert revision is not None
        source: Any = revision.source
        text = "\n".join(lines_of(data(), "src/lib.rs")).encode() + b"\n"
        source._blobs[object_id("blob", text)] = text.replace(b"refuses", b"accepts")
        answer = desk.ask("definition", SUM)
        self.assertEqual(outcome(answer), ("abstained", "citation_mismatch"))
        self.assertEqual(answer["payload"]["items"], [])

    def test_long_text_is_left_out_whole(self) -> None:
        def grow(world: Any) -> None:
            body = [f"    // {'x' * 90} {n}" for n in range(100)]
            put(world, "src/lib.rs", [*lines_of(world, "src/lib.rs"), "pub fn long() {", *body, "}"])

        [item] = Asker(grow).ask("definition", "calc::long")["payload"]["items"]
        self.assertIsNone(item["text"])
        self.assertEqual(item["notes"], ["public", "text_left_out"])

    def test_warm_citation_rereads_the_entire_pinned_blob(self) -> None:
        desk = Asker()
        world = desk.world
        asked = request(world, "definition", SUM, "r1")
        prior = world.engine.ask(desk.access, asked, world.now)
        citation = prior["payload"]["items"][0]["citation"]
        revision = world.workspace.get(CORE, citation["commit"])
        assert revision is not None
        source: Any = revision.source
        original = source.blob(citation["blob"])
        source._blobs[citation["blob"]] = original + b"\n// synthetic warm change outside the citation\n"
        for missing in (False, True):
            if missing:
                del source._blobs[citation["blob"]]
            answer = world.engine.ask(desk.access, asked, world.now)
            self.assertEqual(outcome(answer), ("abstained", "citation_mismatch"))
            self.assertEqual(answer["payload"]["items"], [])
            self.assertNotIn(b"synthetic warm change", canonical(answer))
            self.refused("stale_answer", world.engine.check, desk.access, asked, prior, world.now)

    def test_revision_withdrawn_during_final_validation_cannot_reach_the_answer(self) -> None:
        desk = Asker()
        world = desk.world
        asked = request(world, "definition", SUM, "r1")
        revision = world.commits[CORE, "r1"]
        original_hold = desk.access.hold

        @contextmanager
        def withdraw(operations, identities, now):
            with original_hold(operations, identities, now):
                if world.workspace.get(CORE, revision) is not None:
                    world.workspace.withdraw(CORE, revision)
                yield

        with patch.object(desk.access, "hold", side_effect=withdraw):
            answer = world.engine.ask(desk.access, asked, world.now)
        self.assertEqual(outcome(answer), ("abstained", "no_readable_answer"))
        self.assertEqual(answer["payload"]["items"], [])


class Silence(ContractTest):
    def test_nothing_of_a_barred_file_gets_out(self) -> None:
        """Not as a caller, a count or a word, although it calls checked_sum."""
        whole, without = Asker(), Asker(lambda world: put(world, "src/unreleased.rs", None))

        def plain(desk: Asker, *asked: Any) -> bytes:
            payload = copy(desk.ask(*asked)["payload"])
            payload["revisions"].sort(key=lambda row: (row["repository"], row["current"]))
            text = json.dumps(payload | {"request": ""}, sort_keys=True)
            for (_, name), commit in desk.world.commits.items():
                text = text.replace(commit, name)
            for row in payload["revisions"]:
                text = text.replace(row["tree"], "tree")
            return text.encode()

        for _, question, symbol, core, base in QUESTIONS:
            if question == "dependencies":
                continue  # The OS manifest pins the commit itself, and the two worlds differ there.
            with self.subTest(question=question, symbol=symbol):
                left, right = (plain(desk, question, symbol, core, base) for desk in (whole, without))
                self.assertNotIn(CANARY.encode(), left)
                self.assertNotIn(b"unreleased", left)
                if question not in ("affected", "regression"):  # These report the same pin.
                    self.assertEqual(left, right)


class Rights(Case):
    def test_the_file_is_found_once_it_may_be_read(self) -> None:
        desk = Asker(lambda world: world["grants"][0].update(paths=None))
        self.assertIn(f"item:[file src/unreleased.rs]::{CANARY}_budget",
                      items(desk.ask("definition", f"{CANARY}_budget"), "definition"))

    def test_right_lost_after_the_views_are_cached(self) -> None:
        desk = Asker()
        asked = request(desk.world, "affected", SUM, "r1")
        engine, now = desk.world.engine, desk.world.now
        first = engine.ask(desk.access, asked, now)
        built = desk.world.workspace.built
        self.assertEqual(engine.ask(desk.access, asked, now), first)
        self.assertEqual(desk.world.workspace.built, built)
        engine.check(desk.access, asked, first, now)
        desk.world.withdraw_right(CORE, "tests/sum.rs")
        second = engine.ask(desk.access, asked, now)
        self.assertEqual(items(second, "test"), {})
        self.assertIn("no_test_found", findings(second))
        self.assertNotIn(b"tests/sum.rs", canonical(second))
        self.refused("stale_answer", engine.check, desk.access, asked, first, now)
        desk.world.withdraw_right(CORE, "src/lib.rs")
        self.assertEqual(outcome(engine.ask(desk.access, asked, now)), ("abstained", "no_readable_answer"))

    def test_right_lost_while_the_answer_is_made(self) -> None:
        desk = Asker()

        class Racing(Access):
            lost = False

            @contextmanager
            def hold(self, operations: Iterable[str], identities: Iterable[str], now: str) -> Iterator[None]:
                if not self.lost:
                    self.lost = True
                    desk.world.withdraw_right(CORE, "tests/sum.rs")
                with super().hold(operations, identities, now):
                    yield

        held = desk.access
        racing = Racing(held.engine, held.principal, held.purpose, held.audience, held.decisions)
        answer = desk.ask("affected", SUM, access=racing)
        self.assertTrue(racing.lost)
        self.assertNotIn(b"tests/sum.rs", canonical(answer))
        self.assertIn("item:calc::total", items(answer, "caller"))

    def test_rights_that_never_settle(self) -> None:
        class Never(Access):
            @contextmanager
            def hold(self, operations: Iterable[str], identities: Iterable[str], now: str) -> Iterator[None]:
                with super().hold(operations, [*identities, *(["source:git_blob:" + "0" * 64] if identities else [])], now):
                    yield

        held = self.desk.access
        never = Never(held.engine, held.principal, held.purpose, held.audience, held.decisions)
        answer = self.desk.ask("definition", SUM, access=never)
        self.assertEqual(outcome(answer), ("abstained", "rights_changed"))
        self.assertEqual((answer["payload"]["items"], answer["payload"]["revisions"]), ([], []))

    def test_last_uncited_right_lost_before_abstention_hides_revision_metadata(self) -> None:
        desk = Asker(lambda world: world["grants"][0].update(paths=["src/lib.rs"]))
        world = desk.world
        asked = request(world, "definition", "synthetic_absent_symbol", "r1")
        held = desk.access
        original_hold = held.hold
        before = world.engine.ask(held, asked, world.now)
        self.assertFalse(before["payload"]["items"])
        self.assertIn(CORE, {row["repository"] for row in before["payload"]["revisions"]})
        lost = False

        @contextmanager
        def withdraw(operations, identities, now):
            nonlocal lost
            if not lost:
                lost = True
                world.withdraw_right(CORE, "src/lib.rs")
            with original_hold(operations, identities, now):
                yield

        with patch.object(held, "hold", side_effect=withdraw):
            after = world.engine.ask(held, asked, world.now)
        self.assertFalse(after["payload"]["items"])
        self.assertNotIn(world.commits[CORE, "r1"].encode(), canonical(after))

    def test_the_request_cannot_choose_who_asks(self) -> None:
        for field, value in (("caller", "worker:other"), ("purpose", "training"), ("audience", "public")):
            with self.subTest(field):
                self.refused(f"{field}_mismatch", self.desk.ask, "definition", SUM, **{field: value})
        for extra in ("permissions", "decisions", "grants"):
            with self.subTest(extra):
                self.refused("unknown_field", self.desk.ask, "definition", SUM, **{extra: ["everything"]})


class Grants(ContractTest):
    def test_reading_is_not_permission_for_a_model(self) -> None:
        desk = Asker(lambda world: world["grants"][0].update(operations=["retrieval"]))
        self.assertEqual(outcome(desk.ask("definition", SUM))[0], "answered")
        model = desk.world.access("local_model")
        self.assertEqual(outcome(desk.ask("definition", SUM, access=model, destination="local_model")),
                         ("abstained", "no_readable_answer"))
        self.assertEqual(outcome(desk.ask("definition", "banner", access=model, destination="local_model"))[0], "answered")

    def test_a_prohibition_wins(self) -> None:
        def prohibit(world: Any) -> None:
            world["grants"].append(copy(world["grants"][0]) | {"paths": ["src/lib.rs"], "effect": "prohibit"})

        self.assertEqual(outcome(Asker(prohibit).ask("definition", SUM)), ("abstained", "no_readable_answer"))

    def test_an_unreadable_place_does_not_leave_a_rule_linked(self) -> None:
        """Another file states the rule differently. Without it the rule must not look settled."""
        def differ(world: Any) -> None:
            repo = world["repositories"][0]
            for name, role in (("reference", "reference"), ("circuit", "constraint"), ("other", "implementation")):
                put(world, f"src/{name}.txt", ["ties to even" if name != "other" else "ties to up"])
                repo["rules"].append(copy(repo["rules"][0]) | {
                    "name": name, "path": f"src/{name}.txt", "role": role, "pattern": r"ties to (\w+)",
                    "value": {"type": "rounding", "map": [{"text": "even", "value": "nearest_ties_even"},
                                                          {"text": "up", "value": "nearest_ties_up"}]}})
            world["grants"][0]["paths"] += ["src/reference.txt", "src/circuit.txt"]

        barred = items(Asker(differ).ask("specifications", "half_even"), "rule")["numeric:spec/rounding"]
        self.assertEqual((barred["status"], barred["notes"]), ("unknown", ["evidence_missing"]))

        def allowed(world: Any) -> None:
            differ(world)
            world["grants"][0]["paths"].append("src/other.txt")

        shown = items(Asker(allowed).ask("specifications", "half_even"), "rule")["numeric:spec/rounding"]
        self.assertEqual(shown["status"], "contradicted")

    def test_the_quick_world_gives_the_same_answers(self) -> None:
        """Other classes use it, so it has to agree with the engine, also about barred files."""
        def bar(world: Any) -> None:
            world["grants"][0]["paths"].remove("src/round.rs")

        for change in (lambda world: None, bar):
            real, quick = Asker(change), Quick(change)
            for question, symbol in (("regression", "half_even"), ("evidence", CLAIM), ("gaps", SUM)):
                with self.subTest(question):
                    first, second = (desk.ask(question, symbol, "r1") for desk in (real, quick))
                    self.assertEqual(first["payload"], second["payload"])


class Staleness(Case):
    def test_same_question_same_bytes(self) -> None:
        other = Asker()
        for question, symbol, core, base in (("regression", SUM, "r2", "r1"), ("evidence", CLAIM, "r1", None)):
            runs = {canonical(desk.ask(question, symbol, core, base)) for desk in (self.desk, self.desk, other)}
            self.assertEqual(len(runs), 1)
            self.assertEqual(canonical(load(next(iter(runs)))), next(iter(runs)))

    def test_withdrawn_revision_and_moved_branch(self) -> None:
        desk = Asker()
        engine, now, workspace = desk.world.engine, desk.world.now, desk.world.workspace
        asked = request(desk.world, "changes", SUM, "r2", "r1")
        answer = engine.ask(desk.access, asked, now)
        self.assertEqual({row["commit"]: row["current"] for row in answer["payload"]["revisions"]}, {
            desk.world.commits[CORE, "r1"]: False, desk.world.commits[CORE, "r2"]: True,
            desk.world.commits[OS, "r1"]: True})
        workspace.refs.observe(CORE, "main", "f" * 40, set())
        self.refused("stale_answer", engine.check, desk.access, asked, answer, now)
        moved = engine.ask(desk.access, asked, now)
        engine.check(desk.access, asked, moved, now)
        workspace.withdraw(CORE, desk.world.commits[CORE, "r1"])
        self.refused("stale_answer", engine.check, desk.access, asked, moved, now)
        self.assertEqual(outcome(engine.ask(desk.access, asked, now)), ("abstained", "no_base_revision"))

    def test_an_edited_answer_or_another_question(self) -> None:
        engine, now = self.desk.world.engine, self.desk.world.now
        asked = request(self.desk.world, "definition", SUM, "r1")
        answer = engine.ask(self.desk.access, asked, now)
        engine.check(self.desk.access, asked, answer, now)
        edited = copy(answer)
        edited["payload"]["items"][0]["status"] = "inactive"
        self.refused("digest_mismatch", engine.check, self.desk.access, asked, edited, now)
        self.refused("stale_answer", engine.check, self.desk.access, asked, reseal(edited), now)
        self.refused("stale_answer", engine.check, self.desk.access, asked | {"symbol": TOTAL}, answer, now)
        decision = self.desk.access.decisions[0]  # type: ignore[index]
        self.refused("wrong_kind", engine.check, self.desk.access, asked, decision, now)

    def test_decisions_expire(self) -> None:
        self.desk.world.now, now = "2030-01-01T00:20:00Z", self.desk.world.now
        try:
            self.assertEqual(outcome(self.desk.ask("definition", SUM)), ("abstained", "no_readable_answer"))
        finally:
            self.desk.world.now = now


class Details(ContractTest):
    """What a reader could wrongly conclude if a small step were left out."""

    def test_package_declarations(self) -> None:
        def crates(world: Any) -> None:
            put(world, "Cargo.toml", ["[package]", 'name = "kernel"', "# calc is pinned", "[dependencies]",
                                      'calc-extra = "=1.0.0"', 'calc = "=0.1.0"'], repository=OS)
            put(world, "tools/Cargo.toml", ["[package]", 'name = "tool"', "[dependencies]", 'helper = "=2.0.0"'],
                repository=OS)
            put(world, "tools/src/lib.rs", ["pub fn run() {}"], repository=OS)
            put(world, "requirements.txt", ["calc==9"], repository=OS)

        desk = Quick(crates)
        kernel = items(desk.ask("dependencies", "frames_needed"), "dependency")
        self.assertEqual({k: (v["status"], v["citation"]["span"]) for k, v in kernel.items()},
                         {"calc": ("declared", [6, 6]), "calc-extra": ("declared", [5, 5])})
        self.assertEqual(set(items(desk.ask("dependencies", "tool::run"), "dependency")), {"helper"})

    def test_declaration_without_a_line_of_its_own(self) -> None:
        def table(world: Any) -> None:
            put(world, "Cargo.toml", ["[package]", 'name = "kernel"', "[dependencies]",
                                      '"\\u0063alc" = "=1.0.0"'], repository=OS)

        answer = Quick(table).ask("dependencies", "frames_needed")
        self.assertEqual(outcome(answer), ("abstained", "no_evidence_found"))
        self.assertIn("declaration_not_located", findings(answer))

    def test_references(self) -> None:
        desk = Quick()
        inside = items(desk.ask("dependencies", TOTAL), "dependency")
        self.assertEqual((inside["item:calc::checked_sum"]["status"], inside["item:calc::checked_sum"]["notes"]),
                         ("resolved", ["references"]))
        # What a module holds is not what it depends on.
        self.assertEqual(outcome(desk.ask("dependencies", f"{CORE}#module:calc::round")), ("abstained", "no_evidence_found"))

    def test_other_repository_without_a_dependency_or_with_another_pin(self) -> None:
        desk = Quick()
        mine = desk.ask("affected", f"{OS}#item:kernel::frames::frames_needed")
        self.assertNotIn("cross_repository_use_not_resolved", findings(mine))
        self.assertNotIn("cross_repository_version_mismatch", findings(desk.ask("affected", SUM)))
        self.assertIn("cross_repository_version_mismatch", findings(desk.ask("affected", SUM, "r2")))

    def test_document_that_reaches_a_caller(self) -> None:
        answer = Quick().ask("affected", SUM)
        self.assertEqual(items(answer, "document")["Overflow"]["about"], SUM)

    def test_a_rule_that_is_linked_and_then_loses_a_place(self) -> None:
        """Both ways round: with every place readable it is linked, and only then."""
        def whole(world: Any) -> None:
            repo = world["repositories"][0]
            for name, role in (("reference", "reference"), ("circuit", "constraint")):
                put(world, f"src/{name}.txt", ["ties to even"])
                repo["rules"].append(copy(repo["rules"][0]) | {
                    "name": name, "path": f"src/{name}.txt", "role": role, "pattern": r"ties to (\w+)"})
                world["grants"][0]["paths"].append(f"src/{name}.txt")

        desk = Quick(whole)
        rule = "numeric:spec/rounding"
        answer = desk.ask("specifications", "half_even")
        self.assertEqual(items(answer, "rule")[rule]["status"], "linked")
        self.assertEqual(items(desk.ask("gaps", "half_even"), "rule"), {})
        self.assertNotIn("no_specification_found", findings(desk.ask("gaps", "half_even")))
        self.assertEqual(items(desk.ask("regression", "half_even", "r2", "r1"), "rule")[rule]["status"], "stale")

        def beside(world: Any) -> None:
            whole(world)
            put(world, "src/round.rs", ["// A note.", *lines_of(world, "src/round.rs")], "r2")
            put(world, "src/lib.rs", lines_of(world, "src/lib.rs"), "r2")
            put(world, "tests/round.rs", [line.replace("(3), 2", "(5), 2") for line in lines_of(world, "tests/round.rs")],
                "r2")
            put(world, "specs/numeric.json", lines_of(world, "specs/numeric.json"), "r2")

        def hide(world: Any) -> None:
            beside(world)
            world["grants"][0]["paths"].remove("src/circuit.txt")

        shown = Quick(beside).ask("regression", "half_even", "r2", "r1")
        barred = Quick(hide).ask("regression", "half_even", "r2", "r1")
        self.assertNotIn("contract_edited_in_place", findings(shown))
        self.assertNotEqual(items(barred, "rule").get(rule, {}).get("status"), "linked")

    def test_a_comment_above_a_symbol_belongs_to_it_and_code_does_not(self) -> None:
        desk = Quick()
        self.assertEqual(set(items(desk.ask("specifications", "half_even"), "rule")), {"numeric:spec/rounding"})
        self.assertEqual(set(items(desk.ask("specifications", "RANGE"), "rule")), {"numeric:spec/range"})
        self.assertEqual(outcome(desk.ask("specifications", "Rounds")), ("abstained", "no_evidence_found"))

    def test_contract_that_cannot_be_read(self) -> None:
        def vague(world: Any) -> None:
            lines = lines_of(world, "specs/numeric.json")
            put(world, "specs/numeric.json", [line.replace("version", "edition") for line in lines], "r2")

        desk = Quick(vague)
        self.assertIn("specification_not_read", findings(desk.ask("gaps", "ties_even", "r2")))
        self.assertIn("specification_not_read", findings(desk.ask("regression", "ties_even", "r2", "r1")))
        self.assertNotIn("specification_not_read", findings(desk.ask("gaps", "half_even")))

    def test_only_a_base_has_the_specification(self) -> None:
        def later(world: Any) -> None:
            put(world, "specs/numeric.json", None, "r2")

        answer = Quick(later).ask("regression", "ties_even", "r2", "r1")
        self.assertEqual(outcome(answer)[0], "answered")
        self.assertEqual(items(answer, "rule"), {})

    def test_moved_file_and_changed_interface_are_noted_only_then(self) -> None:
        desk = Quick()
        for name in (SUM, "half_even"):
            self.assertNotIn("file_moved", next(iter(items(desk.ask("changes", name, "r2", "r1"), "after").values()))["notes"])
        self.assertEqual(items(desk.ask("changes", SUM, "r2", "r1"), "after")["item:calc::checked_sum"]["notes"], [])

        def widen(world: Any) -> None:
            put(world, "src/lib.rs", [line.replace("b: u64)", "b: u128)") for line in lines_of(world, "src/lib.rs", "r2")],
                "r2")

        wide = Quick(widen)
        self.assertEqual(items(wide.ask("changes", SUM, "r2", "r1"), "after")["item:calc::checked_sum"]["notes"],
                         ["interface_changed"])
        everything = wide.ask("changes", None, "r2", "r1")
        self.assertEqual(items(everything, "after")["item:calc::checked_sum"]["notes"], ["interface_changed"])
        self.assertNotIn("something_it_uses_changed", findings(wide.ask("changes", SUM, "r2", "r1")))

    def test_whole_revision_pairs_renames_and_leaves_out_files(self) -> None:
        answer = Quick().ask("changes", None, "r2", "r1")
        after = items(answer, "after")
        self.assertEqual((after["item:calc::round::ties_even"]["status"], after["item:calc::round::ties_even"]["about"]),
                         ("renamed", f"{CORE}#item:calc::round::half_even"))
        self.assertNotIn("item:calc[test round]::half_goes_to_even", after)
        for role in ("before", "after"):
            self.assertFalse({v["kind"] for v in items(answer, role).values()} & {"file", "module"})
            self.assertFalse([k for k, v in items(answer, role).items() if v["status"] == "added"])

    def test_dropped_type_in_a_test_file_is_not_a_removed_test(self) -> None:
        def helper(world: Any) -> None:
            put(world, "tests/sum.rs", [*lines_of(world, "tests/sum.rs"), "struct Helper;"])
            put(world, "tests/sum.rs", lines_of(data(), "tests/sum.rs"), "r2")

        answer = Quick(helper).ask("regression", None, "r2", "r1")
        self.assertEqual({k for k, v in items(answer, "test").items() if v["status"] == "deleted"},
                         {"item:calc[test round]::half_goes_to_even"})

    def test_assertions(self) -> None:
        def weak(world: Any) -> None:
            lines = [line.replace("assert_eq!(checked_sum(u64::MAX, 1), None);", "checked_sum(u64::MAX, 1);")
                     for line in lines_of(world, "tests/sum.rs")]
            put(world, "tests/sum.rs", lines)

        self.assertIn("no_assertion_found", findings(Quick(weak).ask("gaps", SUM)))
        found = findings(Quick().ask("gaps", SUM))
        self.assertFalse({"no_assertion_found", "no_test_found", "no_specification_found", "no_claim_found"} & found)

    def test_gaps_of_claims(self) -> None:
        """Supported claims are no gap. The others are."""
        claims = items(Quick().ask("gaps", SUM), "claim")
        self.assertEqual({k: v["status"] for k, v in claims.items()}, {"claim:sum-hides-inputs": "insufficient"})

    def test_files_that_were_not_parsed(self) -> None:
        def broken(world: Any) -> None:
            put(world, "src/broken.rs", ["fn open( {"])
            world["grants"][0]["paths"].append("src/broken.rs")

        self.assertIn("file_not_parsed", findings(Quick(broken).ask("gaps", SUM)))
        self.assertNotIn("file_not_parsed", findings(Quick().ask("gaps", SUM)))

    def test_claims_in_two_repositories_and_on_two_names(self) -> None:
        def both(world: Any) -> None:
            other = copy(world["repositories"][0]["claims"]["nodes"][0])
            other["place"]["path"] = "docs/boot.md"
            world["repositories"][1]["claims"] = {"nodes": [other], "edges": []}

        self.assertEqual(outcome(Quick(both).ask("evidence", CLAIM)), ("abstained", "ambiguous_symbol"))
        # A node that is not a claim is not a claim's name.
        self.assertEqual(outcome(Quick().ask("evidence", "run:sum-cases")), ("abstained", "no_readable_answer"))

    def test_how_each_piece_of_evidence_is_described(self) -> None:
        def pending(world: Any) -> None:
            nodes = world["repositories"][0]["claims"]["nodes"]
            next(row for row in nodes if row["id"] == "run:sum-cases")["outcome"] = None

        shown = items(Quick().ask("evidence", CLAIM), "evidence")
        self.assertEqual(shown["run:sum-cases"]["notes"], ["property_arithmetic", "run_passed", "test"])
        waiting = Quick(pending).ask("evidence", CLAIM)
        self.assertEqual(items(waiting, "evidence")["run:sum-cases"]["notes"], ["not_run", "property_arithmetic", "test"])
        self.assertEqual(outcome(waiting), ("abstained", "claim_not_supported"))
        code = items(Quick().ask("evidence", CLAIM), "dependency")["code:checked-sum"]
        self.assertEqual((code["citation"]["path"], code["citation"]["span"], code["notes"]), ("src/lib.rs", [5, 7], []))

    def test_implementation_recorded_for_a_whole_file(self) -> None:
        def file(world: Any) -> None:
            node = next(row for row in world["repositories"][0]["claims"]["nodes"] if row["id"] == "code:checked-sum")
            node["place"]["symbol"] = None

        desk = Quick(file)
        self.assertEqual(set(items(desk.ask("evidence", TOTAL), "claim")), {CLAIM, "claim:sum-hides-inputs"})
        self.assertEqual(outcome(desk.ask("evidence", "RANGE")), ("abstained", "no_evidence_found"))

    def test_a_hidden_node_elsewhere_changes_nothing(self) -> None:
        def aside(world: Any) -> None:
            put(world, "claims/private.json", ["{}"])
            next(row for row in world["repositories"][0]["claims"]["nodes"]
                 if row["id"] == "source:adder-note")["place"]["path"] = "claims/private.json"

        self.assertEqual(outcome(Quick(aside).ask("evidence", CLAIM))[0], "answered")

    def test_empty_file(self) -> None:
        def empty(world: Any) -> None:
            put(world, "src/round/nothing.rs", [])
            put(world, "src/round.rs", ["pub mod nothing;", *lines_of(world, "src/round.rs")])
            world["grants"][0]["paths"].append("src/round/nothing.rs")

        answer = Quick(empty).ask("definition", "calc::round::nothing")
        self.assertEqual((outcome(answer), findings(answer)), (("abstained", "no_evidence_found"), {"nothing_to_cite"}))

    def test_base_is_readable_and_head_is_not(self) -> None:
        def gone(world: Any) -> None:
            for path in ("src/lib.rs", "src/round.rs", "tests/sum.rs"):
                put(world, path, None, "r2")

        self.assertEqual(outcome(Quick(gone).ask("definition", SUM, "r2", "r1")), ("abstained", "only_in_base_revision"))

    def test_older_views_are_dropped_and_built_again(self) -> None:
        desk = Quick()
        workspace = desk.world.workspace
        revision = workspace.get(CORE, desk.world.commits[CORE, "r1"])
        assert revision is not None
        self.refused("revision_already_added", workspace.add, revision)
        paths = sorted(revision.identities)
        first = workspace.view(revision, frozenset(paths[:1]))
        for some in list(combinations(paths, 3))[:KEPT_VIEWS + 1]:
            workspace.changes(first, workspace.view(revision, frozenset(some)))
        self.assertEqual(len(workspace._views), KEPT_VIEWS)
        self.assertLessEqual(len(workspace._changes), KEPT_VIEWS)
        self.assertIsNot(workspace.view(revision, frozenset(paths[:1])), first)
        self.refused("citation_mismatch", first.lines, "src/none.rs")

    def test_faults_of_the_program_are_not_hidden_as_abstentions(self) -> None:
        desk = Quick()
        with patch.dict(answers.QUESTIONS, definition=lambda case: self.fail_with("broken_here")):
            self.refused("broken_here", desk.ask, "definition", SUM)

    @staticmethod
    def fail_with(code: str) -> Any:
        raise ContractError(code)

    def test_faults_below_the_rules_are_not_hidden(self) -> None:
        def broken(*arguments: Any) -> Any:
            raise ContractError("broken_here")

        with patch("engineering_query.workspace.build_spec", broken):
            self.refused("broken_here", Quick().ask, "definition", SUM)

    def test_a_linked_change_with_a_hidden_place_is_unknown(self) -> None:
        def world(shown: bool) -> Any:
            def change(content: Any) -> None:
                repo = content["repositories"][0]
                for path in ("src/lib.rs", "src/round.rs", "tests/round.rs", "specs/numeric.json"):
                    put(content, path, lines_of(content, path), "r2")
                for name, role in (("reference", "reference"), ("circuit", "constraint"), ("other", "implementation")):
                    put(content, f"src/{name}.txt", ["ties to even", name], "r2" if name == "circuit" else "r1")
                    repo["rules"].append(copy(repo["rules"][0]) | {
                        "name": name, "path": f"src/{name}.txt", "role": role, "pattern": r"ties to (\w+)"})
                    if shown or name != "other":
                        content["grants"][0]["paths"].append(f"src/{name}.txt")
            return change

        for shown, status in ((True, "linked"), (False, "unknown")):
            with self.subTest(shown):
                answer = Quick(world(shown)).ask("regression", "half_even", "r2", "r1")
                self.assertEqual(items(answer, "rule")["numeric:spec/rounding"]["status"], status)
                self.assertNotIn(b"other.txt" if not shown else b"nothing", canonical(answer))

    def test_one_revoked_piece_of_evidence(self) -> None:
        desk = Quick()
        revision = desk.world.workspace.get(CORE, desk.world.commits[CORE, "r1"])
        assert revision is not None and revision.claims is not None
        desk.world.store.revoke(revision.claims.graph.nodes["run:sum-cases"]["digest"])
        desk.access = desk.world.access()
        shown = items(desk.ask("evidence", CLAIM), "evidence")
        self.assertEqual({k: v["status"] for k, v in shown.items()},
                         {"run:sum-cases": "evidence_withdrawn", "run:sum-cases-again": "reruns"})
        self.assertNotIn("not_run", items(desk.ask("evidence", CLAIM), "claim")[CLAIM]["notes"])

    def test_dependency_on_a_repository_outside_the_request(self) -> None:
        def lock(world: Any) -> None:
            lines = lines_of(world, "Cargo.toml", repository=OS)
            put(world, "Cargo.toml", [*lines, 'helper = "=1.0.0"',
                                      f'bare = {{ git = "https://{CORE}" }}'], repository=OS)
            put(world, "Cargo.lock", ["[[package]]", 'name = "calc"', 'version = "0.1.0"',
                                      f'source = "git+https://{CORE}#{"a" * 40}"'], repository=OS)

        desk = Quick(lock)
        system = request(desk.world, "definition", "x", "r1", None)["repositories"][1:]
        alone = items(desk.ask("dependencies", "frames_needed", repositories=system), "dependency")
        self.assertEqual({v["status"] for v in alone.values()}, {"declared"})
        both = items(desk.ask("dependencies", "frames_needed"), "dependency")
        self.assertEqual({k: v["status"] for k, v in both.items()},
                         {"calc": "pins_disagree", "helper": "declared", "bare": "not_pinned"})
        rows = desk.ask("affected", SUM)["payload"]["findings"]
        self.assertEqual({row["subject"] for row in rows if row["code"].startswith("cross_")}, {f"{OS}:kernel"})

    def test_a_copy_beside_the_renamed_symbol(self) -> None:
        """Asked about either of two possible new names, neither is said to be the rename."""
        def twice(world: Any) -> None:
            lines = lines_of(world, "src/round.rs", "r2")
            put(world, "src/round.rs", lines + [line.replace("ties_even", "ties_again") for line in lines[14:]], "r2")

        self.assertEqual(outcome(Quick(twice).ask("changes", "ties_again", "r2", "r1")), ("abstained", "ambiguous_rename"))

    def test_deleted_symbol_has_no_missing_test(self) -> None:
        def drop(world: Any) -> None:
            put(world, "src/lib.rs", lines_of(world, "src/lib.rs", "r2")[:12], "r2")

        rows = Quick(drop).ask("regression", "quick_total", "r2", "r1")["payload"]["findings"]
        self.assertNotIn("no_test_found", {row["code"] for row in rows})

    def test_base_whose_contract_cannot_be_read(self) -> None:
        def vague(world: Any) -> None:
            lines = lines_of(world, "specs/numeric.json")
            put(world, "specs/numeric.json", [line.replace("version", "edition") for line in lines])

        desk = Quick(vague)
        for question in ("gaps", "regression"):
            self.assertIn("specification_not_read", findings(desk.ask(question, "ties_even", "r2", "r1")))

    def test_met_obligations_are_no_gap(self) -> None:
        self.assertFalse([code for code in findings(Quick().ask("gaps", "half_even")) if code.startswith("obligation_")])

    def test_a_section_is_cited_instead_of_its_document(self) -> None:
        def preamble(world: Any) -> None:
            put(world, "specs/overflow.md", ["See `checked_sum`.", "", *lines_of(world, "specs/overflow.md")])

        found = items(Quick(preamble).ask("specifications", SUM), "specification")
        self.assertEqual({row["kind"] for row in found.values()}, {"section"})

    def test_claims_need_a_place(self) -> None:
        graph = claim_graph.Graph([claim_graph.node("a", "assumption", "r", sha256(b""), author="worker:agent")], [])
        self.refused("claim_without_source", Claims, graph, {})


class Requests(ContractTest):
    def test_refused_requests(self) -> None:
        repo = {"id": CORE, "commit": "a" * 40, "base": None}
        good = {
            "schema_version": "1.0.0", "question": "definition", "caller": "worker:reader", "purpose": "engineering",
            "audience": "organization", "destination": "reader", "repositories": [repo], "symbol": "x",
        }
        self.assertEqual(checked(good), good)
        for code, change in (
            ("unsupported_version", {"schema_version": "2.0.0"}),
            ("schema_violation", {"question": "opinion"}),
            ("schema_violation", {"repositories": [repo | {"commit": "main"}]}),
            ("schema_violation", {"repositories": [repo | {"commit": "a" * 12}]}),
            ("schema_violation", {"repositories": []}),
            ("schema_violation", {"destination": "external_model"}),
            ("schema_violation", {"symbol": ""}),
            ("duplicate_repository", {"repositories": [repo, repo | {"commit": "b" * 40}]}),
            ("base_is_head", {"repositories": [repo | {"base": "a" * 40}]}),
            ("symbol_required", {"symbol": None}),
        ):
            with self.subTest(change=change):
                self.refused(code, checked, good | change)
        self.refused("unsupported_version", checked, [])
        self.assertIsNone(checked(good | {"question": "regression", "symbol": None})["symbol"])

    def test_refused_worlds(self) -> None:
        def broken(change: Any) -> Any:
            world = data()
            change(world, world["repositories"][0])
            return world

        def set_rule(repo: Any, **more: Any) -> None:
            repo["rules"][0].update(more)

        for code, change in (
            ("schema_violation", lambda w, r: r.update(id="github.com/somebody/real")),
            ("invalid_rule", lambda w, r: set_rule(r, pattern="(")),
            ("invalid_rule", lambda w, r: set_rule(r, pattern="no group")),
            ("invalid_rule", lambda w, r: set_rule(r, value={"type": "interval"})),
            ("unknown_node", lambda w, r: r["claims"]["edges"][0].update(seen_at="r9")),
            ("claim_place_ambiguous", lambda w, r: r["claims"]["nodes"][4]["place"].update(
                path="src/round.rs", symbol="apply")),
            ("duplicate_revision", lambda w, r: r["revisions"][1].update(name="r1")),
        ):
            with self.subTest(code):
                self.refused(code, World, broken(change))
        self.refused("schema_violation", World.load, b"[]")

    def test_long_lists_are_cut_and_say_so(self) -> None:
        found = answers.Found()
        cited = {"repository": CORE, "commit": "", "path": "", "span": [1, 1]}
        view: Any = None
        for number in range(answers.MAX_ITEMS + 7):
            found.add(view, "caller", "resolved", "fn", f"{number:04}", cited)
        for number in range(answers.MAX_FINDINGS + 5):
            found.note("no_test_found", f"{number:04}")
        self.assertEqual(len(found.finish()), answers.MAX_ITEMS)
        self.assertEqual(found.findings["items_left_out", None], 7)
        rows = found.rows()
        self.assertEqual(len(rows), answers.MAX_FINDINGS)
        self.assertEqual(rows[-1], {"code": "findings_left_out", "subject": None, "count": 7})


class CommandLine(ContractTest):
    def run_it(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "engineering_query", *arguments], capture_output=True, text=True, check=False,
            cwd=ROOT, env=os.environ | {"PYTHONPATH": "src"},
        )

    def test_ask_check_and_refuse(self) -> None:
        world = World.load(WORLD.read_bytes())
        with tempfile.TemporaryDirectory() as folder:
            asked, saved = Path(folder, "request.json"), Path(folder, "answer.json")
            asked.write_text(json.dumps(request(world, "definition", SUM, "r1")))
            record = self.run_it("ask", str(asked), "--json")
            self.assertEqual((record.returncode, record.stderr), (0, ""))
            self.assertEqual(load(record.stdout.encode())["payload"]["status"], "answered")
            saved.write_text(record.stdout)
            self.assertEqual(self.run_it("check", str(asked), str(saved)).stdout, "still holds\n")

            asked.write_text(json.dumps(request(world, "definition", f"{CANARY}_budget", "r1")))
            barred = self.run_it("ask", str(asked))
            self.assertEqual(barred.returncode, 3)
            self.assertNotIn(CANARY, barred.stdout + barred.stderr)

            asked.write_text(json.dumps(request(world, "definition", CANARY, "r1", caller=f"worker:{CANARY}")))
            refused = self.run_it("ask", str(asked))
            self.assertEqual((refused.returncode, refused.stdout, refused.stderr), (2, "", "refused: caller_mismatch\n"))
            missing = self.run_it("ask", str(Path(folder, CANARY)))
            self.assertEqual((missing.returncode, missing.stderr), (2, "refused: unreadable_file\n"))

    def test_text_cannot_steer_the_terminal(self) -> None:
        self.assertEqual(_plain("a\x1b[2J\u202eb"), "a\\x1b[2J\\u202eb")


class Replay(ContractTest):
    def test_the_demonstration_is_reproducible(self) -> None:
        self.assertEqual(replay(), json.loads(REPLAY.read_bytes()))

    def test_measurement(self) -> None:
        row = measure(60, repeat=1)
        self.assertEqual((row["symbols"], row["files"]), (60, 6))
        self.assertEqual({key: value["items"] for key, value in row["questions"].items()},
                         {"definition": 1, "affected": 50, "regression": 52})
