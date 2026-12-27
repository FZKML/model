"""Practice cases for specialist questions (#163)."""

import json
import random
from dataclasses import replace

from eval_support import EvalWorld
from support import ContractTest

from eval_isolation import DEVELOPMENT
from fzkml_common import canonical, loads
from scorecard.practice import Reply
from scorecard.specialist import (
    MEASURES, SLICES, abstaining_arm, compare, grade, listing, make, reference_arm, stale_arm, suite,
)

ARMS = {"baseline": reference_arm, "stale": stale_arm, "abstaining": abstaining_arm}
LIMITS = {"max_bytes": 4096, "max_ms": 1000}


def answer(task):
    return loads(task.answer.encode())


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
            for task in suite(seed, 60):
                self.assertEqual(reference_arm(task.prompt).output, task.answer, task.id)

    def test_every_change_changes_the_answer(self):
        for name in SLICES:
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
        self.refused("unknown_case", make, "poetry", 1, 0)
        self.refused("unknown_case", make, SLICES[0], 1, -1)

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


class Grading(ContractTest):
    def setUp(self):
        self.whole = make("checker_scope", 1, 0)
        self.quoted = make("checker_scope", 1, 3)
        self.gone = make("checker_scope", 1, 5)

    def test_the_measures_are_separate(self):
        self.assertEqual(judged(self.whole), {
            "state": "answered", "identity": True, "missing": None, "citations": True, "abstention": True, "supported": True})
        short = judged(self.whole, citations=answer(self.whole)["citations"][:1])
        self.assertEqual((short["identity"], short["citations"], short["supported"]), (True, False, True))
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
        for change in ({"prompt": cases[0].prompt + " "}, {"answer": "{}"}, {"id": "eval:1"}, {"id": "specialist:rust_features:x:0"}):
            self.refused("case_contaminated", compare, [replace(cases[0], **change), *cases[1:]], ARMS)

    def test_a_report_holds_counts_and_promotes_nothing(self):
        report = compare(suite(1), ARMS)
        self.assertEqual((report["development"], report["promotes"], report["cases"]), (True, "nothing", 120))
        text = json.dumps(report)
        for task in suite(1):
            self.assertNotIn(task.id, text)
            for cite in answer(task)["citations"]:
                self.assertNotIn(cite, text)
