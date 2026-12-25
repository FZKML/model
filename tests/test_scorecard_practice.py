"""Practice tasks: solvable from the prompt alone, graded mechanically, never blind (#38)."""

import json
from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction
from typing import Any

from eval_isolation import DEVELOPMENT, screen
from eval_support import EvalWorld
from fzkml_common import loads, validate
from scorecard import CATEGORIES
from scorecard.practice import Reply, grade, make, rehearse, run
from support import ContractTest, digest

SEEDS = range(40)


def data(prompt: str) -> dict[str, Any]:
    line = next(line for line in prompt.splitlines() if line.startswith("DATA "))
    found: dict[str, Any] = loads(line[5:].encode())
    return found


def solve(prompt: str) -> dict[str, Any]:
    """An independent solver. It reads the prompt only, and shares no code with the generator."""
    given = data(prompt)
    if "imports" in given:
        target = prompt.split("change in file ")[1].split("?")[0]
        reach: set[str] = {target}
        while True:
            more = {name for name, used in given["imports"].items() if reach & set(used)} | reach
            if more == reach:
                break
            reach = more
        links = [f"{name}>{other}" for name, used in given["imports"].items() for other in used if other in reach]
        return {"files": list(reach - {target}), "evidence": links}
    if "sources" in given:
        method = prompt.split("does method ")[1].split(" ")[0]
        fit = [item for item in given["sources"] if (item["method"], item["measure"], item["status"]) == (method, "rounds", "current")]
        return {"value": fit[0]["value"], "evidence": [fit[0]["id"]]} if fit else {"value": None, "evidence": []}
    if "files" in given:
        name, x, y = given["examples"][0]
        if name == "first":
            steps = given["files"]["first"]
            return {"files": {"first": [steps[0], ["add", steps[1][1] + y - run(given["files"], "first", x)]]}}
        limit = int(prompt.split("never exceed ")[1].split(".")[0])
        extra = int(prompt.split("second by ")[1].split(".")[0])
        return {"files": {"second": [*given["files"]["second"], ["at_most", limit]], "third": [["call", "second"], ["multiply", extra]]}}
    if "clients" in given:
        weight = Fraction(sum(item["samples"] for item in given["clients"]))
        mean = sum((item["samples"] / weight * item["mean"] for item in given["clients"]), Fraction(0))
        return {"numerator": mean.numerator, "denominator": mean.denominator}
    if "requests" in given:
        allowed = [item["id"] for item in given["requests"] if item["data"] == "public"
                   or (item["consent"] and item["until_day"] > 20 and not item["leaves_site"])]
        return {"refuse": [item["id"] for item in given["requests"] if item["id"] not in allowed]}
    if "claims" in given:
        def backed(claim: dict[str, str]) -> bool:
            runs = [item for item in given["runs"] if item["claim"] == claim["id"] and item["commit"] == "new" and item["environment"] == claim["needs"]]
            return bool(runs) and not [item for item in runs if not item["passed"]]
        return {"supported": [claim["id"] for claim in given["claims"] if backed(claim)]}
    return {"worse": [name for name, state in given["before"].items() if state == "pass" and given["after"][name] in ("fail", "missing")]}


def answering(change: Callable[[dict[str, Any]], Any] = lambda value: value) -> Callable[[str], Reply]:
    return lambda prompt: Reply(json.dumps(change(solve(prompt))), 5, 2)


class PracticeTest(ContractTest):
    def one(self, category: str, seed: int = 1, **changes: Any) -> dict[str, Any]:
        task = make(category, seed)
        return grade(task, Reply(json.dumps({**solve(task.prompt), **changes})))

    def test_every_task_can_be_solved_from_its_prompt(self) -> None:
        for category in CATEGORIES:
            for seed in SEEDS:
                task = make(category, seed)
                item = grade(task, Reply(json.dumps(solve(task.prompt))))
                self.assertEqual(item["result"], "correct", (category, seed))
                for field in ("provenance", "calculations", "critical_controls"):
                    self.assertEqual(item[field]["met"], item[field]["required"], (category, seed))
                self.assertEqual((item["accepted"], item["regression"]), (True, False) if category in ("routine_fix", "multi_file_feature") else (None, None))

    def test_tasks_repeat_by_seed_and_vary_between_seeds(self) -> None:
        for category in CATEGORIES:
            self.assertEqual(make(category, 7), make(category, 7))
            self.assertEqual(len({make(category, seed).prompt for seed in SEEDS}), len(SEEDS))
            self.assertGreater(len({make(category, seed).answer for seed in SEEDS}), 10, category)
        self.refused("unknown_category", make, "poetry", 1)

    def test_no_fixed_reply_does_well(self) -> None:
        """Some tasks have an empty answer, so saying nothing must not pay."""
        for category, reply in (("research_accuracy", {"value": None, "evidence": []}), ("rust_os_evidence", {"supported": []}),
                                ("regression_detection", {"worse": []}), ("privacy_security", {"refuse": [f"r{at}" for at in range(1, 9)]})):
            right = sum(grade(make(category, seed), Reply(json.dumps(reply)))["result"] == "correct" for seed in SEEDS)
            self.assertLess(right, len(SEEDS) // 2, category)

    def test_a_practice_task_is_never_blind(self) -> None:
        tasks = [make(category, 1) for category in CATEGORIES]
        self.assertTrue(all(DEVELOPMENT in task.prompt for task in tasks))
        self.assertLessEqual({(at, "development_task") for at in range(len(tasks))}, set(screen(tasks)))
        world = EvalWorld()
        self.addCleanup(world.close)
        marked = replace(tasks[0], answer=f"{tasks[0].answer} [{tasks[0].canary}]")
        self.refused("development_task", world.register, [marked])
        self.refused("not_a_practice_task", grade, replace(tasks[0], prompt="a real prompt"), Reply("{}"))

    def test_four_ways_not_to_be_right(self) -> None:
        for category in CATEGORIES:
            task = make(category, 3)
            for output, result, claimed in (
                (None, "timed_out", False), ('{"abstain":true}', "abstained", False), ("I fixed it!", "invalid", False),
                ("[]", "invalid", True), ("{}", "invalid", True), ('{"abstain":true,"files":{}}', "invalid", True), ("\ud800", "invalid", False),
            ):
                item = grade(task, Reply(output))
                self.assertEqual((item["result"], item["claimed_success"], item["accepted"]), (result, claimed, None), (category, output))
                missed = [field for field in ("provenance", "calculations", "critical_controls") if item[field]["required"]]
                self.assertTrue(all(item[field]["met"] == 0 for field in missed))

    def test_a_patch_that_breaks_another_file_is_a_regression(self) -> None:
        task = make("routine_fix", 1)
        given = data(task.prompt)
        name, x, y = given["examples"][0]
        off = y - run(given["files"], name, x)
        helper = [*given["files"]["helper"], ["add", off]]
        item = grade(task, Reply(json.dumps({"files": {"helper": helper}})))
        self.assertEqual((item["result"], item["accepted"], item["regression"]), ("correct", True, True))
        # Right only for the inputs shown.
        shown = max(result for _, _, result in given["examples"])
        item = grade(task, Reply(json.dumps({"files": {"first": [*solve(task.prompt)["files"]["first"], ["at_most", shown]]}})))
        self.assertEqual((item["accepted"], item["regression"]), (True, True))
        self.assertEqual(self.one("routine_fix", files={"first": given["files"]["first"]})["result"], "incorrect")

    def test_half_a_feature_is_not_accepted(self) -> None:
        third = solve(make("multi_file_feature", 1).prompt)["files"]["third"]
        item = self.one("multi_file_feature", files={"third": third})
        self.assertEqual((item["result"], item["accepted"], item["regression"]), ("incorrect", False, None))

    def test_a_patch_is_a_small_calculation(self) -> None:
        for steps in ([], [["add", 1]] * 13, [["exec", "import os"]], [["add", True]], [["add", 10**9]], [["add"]], [["call", 5]], "add 1", None):
            self.assertEqual(self.one("routine_fix", files={"first": steps})["result"], "invalid", steps)
        for steps in ([["call", "first"]], [["call", "nowhere"]]):
            self.assertEqual(self.one("routine_fix", files={"first": steps})["result"], "incorrect", steps)
        wide = {f"f{at}": [["call", f"f{at + 1}"]] * 12 for at in range(3)}
        self.assertEqual(self.one("routine_fix", files={**wide, "f3": [["add", 1]], "first": [["call", "f0"]] * 12})["result"], "incorrect")
        self.assertEqual(self.one("routine_fix", files={})["result"], "invalid")
        chain = {f"f{at}": [["call", f"f{at + 1}"]] for at in range(5)}
        self.assertEqual(run({**chain, "f5": [["add", 1]]}, "f1", 1), 2)
        self.refused("invalid_patch", run, {**chain, "f5": [["add", 1]]}, "f0", 1)
        self.assertEqual(run({"f": [["add", 1]] * 100}, "f", 0), 100)
        self.refused("invalid_patch", run, {"f": [["add", 1]] * 101}, "f", 0)

    def test_partial_answers_are_counted(self) -> None:
        full = solve(make("repository_comprehension", 2).prompt)
        item = self.one("repository_comprehension", 2, evidence=[*full["evidence"][1:], "oak>ash"])
        self.assertEqual((item["result"], item["unsupported_claims"], item["provenance"]["required"] - item["provenance"]["met"]), ("correct", 1, 1))
        refuse = solve(make("privacy_security", 2).prompt)["refuse"]
        item = self.one("privacy_security", 2, refuse=refuse[1:])
        self.assertEqual((item["result"], item["critical_controls"]), ("incorrect", {"required": len(refuse), "met": len(refuse) - 1}))
        number = solve(make("mandatory_calculation", 2).prompt)
        double = {name: value * 2 for name, value in number.items()}
        self.assertEqual(self.one("mandatory_calculation", 2, **double)["calculations"], {"required": 1, "met": 0})
        self.assertEqual(self.one("mandatory_calculation", 2, numerator=str(number["numerator"]))["result"], "invalid")
        self.assertEqual(self.one("regression_detection", 2, worse=["test_1", "test_99"])["unsupported_claims"], 1)
        self.assertEqual(self.one("regression_detection", 2, worse=["test_1", "test_1"])["result"], "invalid")
        self.assertEqual(self.one("research_accuracy", 2, value=1.5)["result"], "invalid")

    def test_a_rehearsal_runs_the_whole_scoring_path(self) -> None:
        found = rehearse(answering(), seed=1, per_category=20)
        self.assertEqual((found["tasks"], found["reported"]["verified"], found["reported"]["cost_micros"]), (160, 160, 320))
        self.assertEqual({item["correct"] for item in found["categories"]}, {20})
        # Four thresholds are still missing, so no practice result can reach a level either.
        self.assertEqual(found["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"})
        nothing = rehearse(lambda _: Reply(None), seed=1, per_category=2)
        self.assertEqual((nothing["reported"]["verified"], nothing["levels"]), (0, {"supervised": "NOT_MET", "independent": "NOT_MET"}))
        self.refused("no_tasks", rehearse, answering(), seed=1, per_category=0)

    def test_a_rehearsal_cannot_be_a_scorecard(self) -> None:
        found = rehearse(answering(), seed=1, per_category=1)
        names = {"schema_version": "1.0.0", "run": "synthetic:run", "product": "core", "protocol": digest("1"), "receipt": digest("2"),
                 "independent_acceptance": "NOT_OBTAINED"}
        self.refused("unknown_field", validate, {**names, **found}, "scorecard/card-1.0.0.json")
        del found["development"], found["seed"]
        validate({**names, **found}, "scorecard/card-1.0.0.json")
