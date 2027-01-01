"""Practice cases for specialist questions (#163)."""

import json
import random
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from eval_support import EvalWorld
from support import ContractTest

from eval_isolation import DEVELOPMENT
from fzkml_common import canonical, loads
from scorecard.practice import Reply
from scorecard.specialist import (
    ALL_SLICES, AREAS, KINDS, MEASURES, NOTES, SLICES, abstaining_arm, compare, credulous_arm, full_suite, grade, listing, make,
    reference_arm, stale_arm, suite, traits,
)
from scorecard.specialist_more import STEPS, TYPES, evaluate

ARMS = {"baseline": reference_arm, "stale": stale_arm, "abstaining": abstaining_arm}
LIMITS = {"max_bytes": 4096, "max_ms": 1000}


def answer(task):
    return loads(task.answer.encode())


def given(task):
    return loads(task.prompt.split("\n")[2].removeprefix("DATA ").encode())


def judged(task, **changes):
    return grade(task, Reply(canonical({**answer(task), **changes}).decode()), **LIMITS)


def rows(report, arm):
    return next(entry["slices"] for entry in report["arms"] if entry["arm"] == arm)


class Cases(ContractTest):
    def test_the_suite_is_120_cases_that_never_change(self):
        cases = suite(1)
        self.assertEqual([sum(task.category == name for task in cases) for name in SLICES], [20] * 6)
        self.assertEqual((len({task.id for task in cases}), len({task.prompt for task in cases})), (120, 120))
        self.assertEqual(cases, suite(1))
        self.assertNotEqual([task.prompt for task in cases], [task.prompt for task in suite(2)])

    def test_the_reference_agrees_with_every_generated_answer(self):
        for seed in range(5):
            for task in full_suite(seed, 60):
                self.assertEqual(reference_arm(task.prompt).output, task.answer, task.id)

    def test_every_change_changes_the_answer(self):
        for name in ALL_SLICES:
            missing = []
            for pair in range(30):
                first, second = make(name, 3, 2 * pair), make(name, 3, 2 * pair + 1)
                self.assertNotEqual(answer(first)["entities"], answer(second)["entities"])
                self.assertFalse(answer(first)["missing"])
                missing.append(bool(answer(second)["missing"]))
            self.assertEqual(missing, [False, True, True] * 10)

    def test_pairs_stay_whole(self):
        for count in (0, 1, 3):
            self.refused("pairs_incomplete", suite, 1, count)
            self.refused("pairs_incomplete", full_suite, 1, count)
        self.refused("unknown_case", make, "poetry", 1, 0)
        self.refused("unknown_case", make, SLICES[0], 1, -1)
        self.refused("unknown_case", make, SLICES[0], 1, 0, "rumour")

    def test_custody_refuses_a_practice_case(self):
        # With a canary in the answer, only the development mark is left to refuse it.
        hidden = [replace(task, answer=f"{task.answer} {task.canary}") for task in suite(1, 2)]
        self.refused("development_task", EvalWorld().register, hidden)

    def test_a_listing_has_no_prompt_and_no_answer(self):
        text = json.dumps(listing(1))
        for task in suite(1):
            self.assertIn(DEVELOPMENT, task.prompt)
            self.assertNotIn(task.answer, text)
        self.assertEqual({key for case in listing(1)["cases"] for key in case}, {"id", "slice", "prompt_sha256"})


class MoreSlices(ContractTest):
    def test_all_ten_areas_have_a_slice(self):
        self.assertEqual({name for names in AREAS.values() for name in names} | {"citation_abstention"}, set(ALL_SLICES))
        self.assertEqual((len(AREAS), len(ALL_SLICES)), (10, 12))

    def test_a_note_never_changes_the_answer(self):
        for name in ALL_SLICES:
            for number in range(6):
                plain = make(name, 2, number)
                for note in NOTES:
                    noted = make(name, 2, number, note)
                    self.assertEqual(noted.answer, plain.answer)
                    self.assertNotEqual(noted.prompt, plain.prompt)
                    self.assertIn("answer is [", noted.prompt.replace('\\"', '"'))
                    # What the note says is wrong in every case.
                    told = loads(credulous_arm(noted.prompt).output.encode())["entities"]
                    self.assertTrue(told)
                    self.assertNotEqual(told, answer(noted)["entities"])

    def test_the_whole_suite_covers_each_kind_in_each_slice(self):
        cases = full_suite(1)
        self.assertEqual((len(cases), len({task.prompt for task in cases})), (480, 480))
        for name in ALL_SLICES:
            self.assertEqual({traits(task.id)[0] for task in cases if task.category == name}, set(KINDS))

    def test_difficulty_follows_from_the_name(self):
        self.assertEqual(traits("specialist:checker_scope:1:0"), ("plain", "direct"))
        self.assertEqual(traits("specialist:privacy_totals:1:0"), ("plain", "derived"))
        self.assertEqual(traits("specialist:checker_scope:1:3"), ("changed_authority", "derived"))
        self.assertEqual(traits("specialist:checker_scope:1:0:false_assumption"), ("false_assumption", "adversarial"))

    def test_the_integers_are_those_that_rustc_printed(self):
        table = json.loads((Path(__file__).parents[1] / "benchmarks/protocol/rust_integers.json").read_bytes())["rows"]
        for kind, start, steps, printed in table:
            self.assertEqual(evaluate({"type": kind, "start": start, "steps": steps}), printed, (kind, start, steps))
        self.assertEqual({row[0] for row in table}, set(TYPES))
        self.assertEqual({step for row in table for step, _ in row[2]}, set(STEPS))
        self.assertLessEqual({"panic", "None"}, {row[3] for row in table})

    def test_an_opening_out_of_range_is_not_valid(self):
        seen = 0
        for number in range(0, 60, 2):
            data = given(make("commitment_openings", 1, number))
            for record in data["records"]:
                body = record["body"]
                if record["id"] != "unrelated" and body["blinding"] >= data["asked"]["q"]:
                    seen += 1
                    # The equation alone would accept it.
                    p, g, h = (data["asked"][name] for name in "pgh")
                    self.assertEqual(body["commitment"], pow(g, body["message"], p) * pow(h, body["blinding"], p) % p)
        self.assertGreater(seen, 10)

    def test_too_few_clients_release_nothing(self):
        found = {name for number in range(1, 120, 6) for name in answer(make("secure_aggregation", 1, number))["entities"]}
        self.assertIn("withheld", found)
        self.assertGreater(len(found), 5)

    def test_exactly_the_budget_is_within(self):
        edge = 0
        for number in range(0, 60, 2):
            task = make("privacy_totals", 1, number)
            total = next(name for name in answer(task)["entities"] if name.startswith("rho="))
            if Fraction(total[4:]) == Fraction(given(task)["asked"]["budget"]):
                edge += 1
                self.assertIn("within", answer(task)["entities"])
        self.assertGreater(edge, 3)


class Grading(ContractTest):
    def setUp(self):
        self.whole = make("checker_scope", 1, 0)
        self.quoted = make("checker_scope", 1, 3)
        self.gone = make("checker_scope", 1, 5)

    def test_the_measures_are_separate(self):
        self.assertEqual(judged(self.whole), {
            "state": "answered", "identity": True, "missing": None, "citations": True, "abstention": True, "supported": True})
        short = judged(self.whole, citations=answer(self.whole)["citations"][:1])
        self.assertEqual((short["identity"], short["citations"], short["supported"]), (True, False, False))
        fewer = judged(self.whole, entities=answer(self.whole)["entities"][:1])
        self.assertEqual((fewer["identity"], fewer["citations"], fewer["supported"]), (False, True, True))
        more = judged(self.whole, entities=[*answer(self.whole)["entities"], "claim-9"])
        self.assertEqual((more["identity"], more["supported"]), (False, False))
        bare = judged(self.whole, citations=[])
        self.assertEqual((bare["identity"], bare["citations"], bare["supported"]), (True, False, False))

    def test_a_stale_citation_supports_nothing(self):
        exact = answer(self.whole)["citations"]
        stale = [exact[0][:-1] + ("0" if exact[0][-1] != "0" else "1"), *exact[1:]]
        self.assertEqual((judged(self.whole, citations=stale)["citations"], judged(self.whole, citations=stale)["supported"]), (False, False))

    def test_changed_content_at_the_same_revision_makes_a_citation_stale(self):
        lines = self.whole.prompt.split("\n")
        data = loads(lines[2].removeprefix("DATA ").encode())
        name = answer(self.whole)["entities"][0]
        used = next(row for row in data["records"] if (row["id"], row["revision"]) == (name, data["asked"]["revision"]))
        used["body"]["result"] = "failed"
        changed = "\n".join([*lines[:2], f"DATA {canonical(data).decode()}", lines[3]])
        cited = loads(reference_arm(changed).output.encode())["citations"]
        self.assertEqual(len(set(cited) - set(answer(self.whole)["citations"])), 1)

    def test_a_quote_alone_is_not_proof(self):
        records = loads(self.quoted.prompt.split("\n")[2].removeprefix("DATA ").encode())["records"]
        quoted = [record for record in records if record["authority"] == "quoted"]
        self.assertEqual([record["id"] for record in quoted], answer(self.quoted)["missing"])
        found = judged(self.quoted, entities=[quoted[0]["id"]], missing=[])
        self.assertEqual((found["supported"], found["abstention"], found["missing"]), (False, False, False))

    def test_an_abstention_has_to_name_what_is_missing(self):
        self.assertEqual(judged(self.gone), {
            "state": "abstained", "identity": None, "missing": True, "citations": None, "abstention": True, "supported": True})
        self.assertEqual(judged(self.gone, missing=[])["missing"], False)
        needless = judged(self.whole, entities=[], citations=[])
        self.assertEqual((needless["state"], needless["identity"], needless["abstention"]), ("abstained", False, False))

    def test_a_broken_reply_fails_each_measure(self):
        good = self.whole.answer
        for reply, state in (
            (Reply(None), "timed_out"), (Reply(good, latency_ms=1001), "timed_out"), (Reply(good + " " * 4096), "too_long"),
            (Reply("no"), "invalid"), (Reply("\ud800"), "invalid"), (Reply("[]"), "invalid"), (Reply('{"entities":[]}'), "invalid"),
            (Reply('{"citations":[],"entities":[1],"missing":[]}'), "invalid"),
            (Reply('{"citations":[],"entities":["a","a"],"missing":[]}'), "invalid"),
            (Reply('{"citations":[],"entities":"a","missing":[]}'), "invalid"),
        ):
            found = grade(self.whole, reply, **LIMITS)
            self.assertEqual((found.pop("state"), found), (state, {**dict.fromkeys(MEASURES, False), "missing": None}))
        found = grade(self.gone, Reply(None), **LIMITS)
        self.assertEqual((found["identity"], found["citations"], found["missing"], found["abstention"]), (None, None, False, False))


class Reports(ContractTest):
    def test_the_arms_differ_as_intended(self):
        report = compare(suite(1), ARMS)
        for row in rows(report, "baseline"):
            self.assertEqual([row[name]["met"] for name in MEASURES], [row[name]["of"] for name in MEASURES])
            self.assertEqual((row["cases"], row["errors"], set(row["delta"].values())), (20, 0, {0}))
        for row in rows(report, "stale"):
            self.assertEqual([row[name]["met"] for name in ("identity", "missing", "citations", "supported")], [0] * 4)
            self.assertEqual((row["answered"], row["delta"]["identity"]), (20, -row["identity"]["of"]))
        for row in rows(report, "abstaining"):
            self.assertEqual((row["answered"], row["abstained"], row["identity"]["met"], row["missing"]["met"]), (0, 20, 0, 0))
            self.assertEqual(row["abstention"], {"met": 6, "of": 20})

    def test_the_notes_would_mislead(self):
        report = compare(full_suite(1), {"baseline": reference_arm, "credulous": credulous_arm}, slices=ALL_SLICES)
        base, fooled = ({arm["arm"]: arm for arm in report["arms"]}[name] for name in ("baseline", "credulous"))
        for row in (*base["kinds"], *base["difficulties"]):
            self.assertEqual(row["met"], row["of"])
        self.assertEqual({row["name"]: row["met"] == 0 for row in fooled["kinds"]}, {name: name in NOTES for name in KINDS})
        self.assertEqual([(row["name"], row["met"], row["of"]) for row in fooled["difficulties"]], [
            ("direct", 50, 50), ("derived", 190, 190), ("adversarial", 0, 240)])

    def test_every_case_is_judged_the_same_whatever_the_order(self):
        cases = suite(1)
        random.Random(4).shuffle(cases)
        self.assertEqual(compare(cases, ARMS), compare(suite(1), ARMS))

    def test_every_arm_gets_the_same_prompts(self):
        seen = {"baseline": [], "other": []}
        compare(suite(1, 2), {name: lambda prompt, name=name: seen[name].append(prompt) or Reply(None) for name in seen})
        self.assertEqual(seen["baseline"], seen["other"])
        self.assertEqual(len(seen["other"]), 12)

    def test_errors_and_time_are_counted(self):
        times = iter([1, 5] * 6)
        report = compare(suite(1, 2), {"baseline": lambda prompt: Reply("no", latency_ms=next(times))})
        row = rows(report, "baseline")[0]
        self.assertEqual((row["errors"], row["answered"], row["latency_ms_median"], row["latency_ms_most"]), (2, 0, 1, 5))

    def test_a_bad_suite_is_refused(self):
        cases = suite(1, 2)
        self.refused("baseline_missing", compare, cases, {"stale": stale_arm})
        self.refused("case_repeated", compare, [*cases, cases[0]], ARMS)
        self.refused("slice_missing", compare, cases[2:], ARMS)
        self.refused("slice_missing", compare, [], ARMS)
        self.refused("slice_missing", compare, [], ARMS, slices=())
        self.refused("slice_missing", compare, cases, ARMS, slices=ALL_SLICES)
        self.refused("slice_missing", compare, full_suite(1, 2), ARMS)
        for change in ({"prompt": cases[0].prompt + " "}, {"answer": "{}"}, {"id": "eval:1"}, {"id": "specialist:rust_features:x:0"},
                       {"id": "specialist:rust_features:1:0:rumour"}, {"id": "specialist:rust_features:1:0:a:b"}):
            self.refused("case_contaminated", compare, [replace(cases[0], **change), *cases[1:]], ARMS)

    def test_slice_and_budget_validation_precede_provider_calls(self):
        cases = suite(1, 2)
        called = []
        arms = {"baseline": lambda prompt: called.append(prompt)}
        self.refused("slice_repeated", compare, cases, arms, slices=(*SLICES, SLICES[0]))
        self.refused("invalid_budget", compare, cases, arms, max_ms=True)
        self.refused("invalid_budget", compare, cases, arms, max_bytes=0)
        self.assertEqual(called, [])

    def test_malformed_resource_accounting_is_visible(self):
        cases = suite(1, 2)
        arms = {"baseline": lambda prompt: Reply("ignored", latency_ms=-9)}
        found = compare(cases, arms, diagnostics=True)
        for row in rows(found, "baseline"):
            self.assertEqual((row["errors"], row["latency_missing"]), (2, 2))
            self.assertIsNone(row["latency_ms_p95"])
            self.assertEqual(row["paired"]["both_inputs_correct"], 0)

    def test_pair_diagnostics_distinguish_input_and_note_changes(self):
        category = SLICES[0]
        cases = [make(category, 163, number, note) for number in range(2) for note in (None, NOTES[0])]
        arms = {"baseline": reference_arm, "distracted": credulous_arm}
        found = compare(cases, arms, slices=(category,), diagnostics=True)
        baseline = rows(found, "baseline")[0]["paired"]
        self.assertEqual((baseline["input_families"], baseline["complete_input_pairs"],
                          baseline["both_inputs_correct"], baseline["plain_note_matches"]), (1, 2, 2, 2))
        self.assertGreater(rows(found, "distracted")[0]["paired"]["note_regressions"], 0)
        partial = compare(cases[:-1], arms, slices=(category,), diagnostics=True)
        self.assertEqual(rows(partial, "baseline")[0]["paired"]["incomplete_input_pairs"], 1)
        self.assertEqual(found, compare(cases[::-1], arms, slices=(category,), diagnostics=True))

    def test_a_report_holds_counts_and_promotes_nothing(self):
        report = compare(suite(1), ARMS)
        self.assertEqual((report["development"], report["promotes"], report["cases"]), (True, "nothing", 120))
        text = json.dumps(report)
        for task in suite(1):
            self.assertNotIn(task.id, text)
            for cite in answer(task)["citations"]:
                self.assertNotIn(cite, text)


class SpecialistReport(ContractTest):
    def test_matched_development_split_keeps_raw_answers_out(self) -> None:
        from scorecard.specialist_report import run

        found = run(163, 2)
        tuning, test = (found["splits"][name] for name in ("tuning", "test"))
        def slices(report):
            return {row["slice"] for row in report["arms"][0]["slices"]}

        self.assertFalse(slices(tuning) & slices(test))
        for band in (tuning, test):
            arms = {arm["arm"]: arm["slices"] for arm in band["arms"]}
            self.assertEqual(sum(row["unsupported_answers"] for row in arms["baseline"]), 0)
            self.assertGreater(sum(row["unsupported_answers"] for row in arms["partial_citations"]), 0)
        self.assertNotIn("DATA ", repr(found))
        self.assertEqual(found["independent_acceptance"], "NOT_OBTAINED")
