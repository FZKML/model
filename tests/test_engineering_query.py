"""Offline engineering queries: joins, citations, abstention, rights and staleness (#144)."""

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from engineering_support import (
    CANARY,
    CORE,
    OS,
    SUM,
    TOTAL,
    Asker,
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

from engineering_query import World, answers, checked, resolve
from engineering_query.__main__ import _plain
from engineering_query.bench import measure
from engineering_query.demo import QUESTIONS, REPLAY, WORLD, replay
from fzkml_common import canonical, load, sha256
from repo_index.source import object_id
from retrieval import Access

ROOT = Path(__file__).parents[1]
CLAIM = "claim:sum-refuses-overflow"


class Case(ContractTest):
    desk: Asker

    @classmethod
    def setUpClass(cls) -> None:
        cls.desk = Asker()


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


class Relations(Case):
    def test_callers_and_tests_with_their_reasons(self) -> None:
        answer = self.desk.ask("affected", SUM)
        self.assertEqual(set(items(answer, "test")), {
            "item:calc[test sum]::sum_refuses_overflow", "item:calc[test sum]::total_adds_all"})
        self.assertEqual(items(answer, "test")["item:calc[test sum]::sum_refuses_overflow"]["notes"], ["asserts"])
        callers = items(answer, "caller")
        self.assertEqual(callers["item:calc::quick_total"]["about"], TOTAL)
        self.assertEqual(callers["item:calc::total"]["about"], SUM)
        # The OS depends on Core, but no use across the two is resolved.
        self.assertIn("cross_repository_use_not_resolved", findings(answer))
        self.assertNotIn(OS, {item["citation"]["repository"] for item in answer["payload"]["items"]})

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

        answer = Asker(loosen).ask("dependencies", "frames_needed")
        self.assertEqual(items(answer, "dependency")["calc"]["status"], "not_pinned")

    def test_method_matched_by_name_is_counted_not_cited(self) -> None:
        def call(world: Any) -> None:
            put(world, "src/user.rs", ["pub fn user(x: &dyn Anything) -> i64 {", "    x.apply(1)", "}"])
            put(world, "src/lib.rs", ["pub mod user;", *lines_of(world, "src/lib.rs")])
            world["grants"][0]["paths"].append("src/user.rs")

        desk = Asker(call)
        answer = desk.ask("affected", f"{CORE}#item:calc::round::Rounds::apply")
        self.assertNotIn("item:calc::user::user", items(answer, "caller"))
        self.assertIn("matched_by_name_only", findings(answer))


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


class Changes(Case):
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

        desk = Asker(move)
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

        answer = Asker(twice).ask("changes", "half_even", "r2", "r1")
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

        answer = Asker(undo).ask("regression", "RANGE", "r2", "r1")
        self.assertEqual(items(answer, "rule")["numeric:spec/range"]["status"], "contradicted")

    def test_no_base(self) -> None:
        self.assertEqual(outcome(self.desk.ask("changes", SUM, "r2")), ("abstained", "no_base_revision"))
        self.assertEqual(outcome(self.desk.ask("regression", None, "r2")), ("abstained", "no_base_revision"))


class Regression(Case):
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
