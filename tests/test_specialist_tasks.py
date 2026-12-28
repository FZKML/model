"""Practice tasks for specialist work: solvable from the prompt, and hard to game (#38, #39)."""

import json
import re
import unittest
from collections import Counter
from typing import Any

from eval_isolation import DEVELOPMENT, screen
from fzkml_common import loads
from scorecard import CATEGORIES
from scorecard.practice import Reply, grade, make, rehearse
from scorecard.specialist_tasks import PRACTISES
from support import ContractTest

SEEDS = range(60)


def solve(prompt: str) -> dict[str, Any]:
    """An independent solver. It reads the prompt only, and shares no code with the generator."""
    given = loads(next(line for line in prompt.splitlines() if line.startswith("DATA "))[5:].encode())
    if "constructions" in given:
        parts = {item["name"]: item for item in given["constructions"]}

        def kinds(name: str) -> set[str]:
            found = {given["assumptions"][one] for one in parts[name]["relies_on"]}
            for part in parts[name]["parts"]:
                found |= kinds(part)
            return found

        def label(found: set[str]) -> str:
            if "idealized" in found:
                return "idealized"
            return "trust" if "trust" in found else "standard" if found else "unconditional"
        return {"classes": {name: label(kinds(name)) for name in parts}}
    if "budget_milli" in given:
        def spent(where: str) -> int:
            return sum(step["epsilon_milli"] for step in given["steps"] if (step["kind"], step["data"]) == ("query", where))
        total = max(spent("all") + spent(part) for part in ("part_a", "part_b", "part_c"))
        return {"epsilon_milli": total, "within_budget": not total > given["budget_milli"]}
    if "results" in given:
        classes = {}
        for item in given["results"]:
            state = "open"
            if item["revision"] == "current" and item["outcome"] == "counterexample":
                state = "refuted"
            elif item["revision"] == "current" and item["outcome"] == "verified" and not item["admitted"]:
                state = "shown" if item["bound"] is None else "shown_within_bound"
            classes[item["claim"]] = state
        return {"classes": classes}
    if "body" in given:
        return borrow(given["body"])
    if "passages" in given:
        def says(text: str, claim: str) -> bool:
            method, _, value, measure = claim.rstrip(".").split()
            return method in text and f"{value} {measure}" in text
        return {"support": {claim["id"]: [item["id"] for item in given["passages"] if says(item["text"], claim["text"])] for claim in given["claims"]}}
    held = {(item["metric"], item["setup"], item["value"]) for item in given["records"] if item["basis"] == "measured"}
    stands = [item["id"] for item in given["claims"] if (item["metric"], item["setup"], item["value"]) in held]
    return {"stands": stands, "withheld": [item["id"] for item in given["claims"] if item["id"] not in stands]}


def borrow(body: list[str]) -> dict[str, Any]:
    """Ownership rules for straight-line code: a loan lives until the last use of its reference."""
    owned: dict[str, bool] = {}
    loans: list[tuple[str, str, bool]] = []
    for number, line in enumerate(body, start=1):
        rest = "\n".join(body[number - 1:])
        live = [(owner, writes) for holder, owner, writes in loans if re.search(rf"\b{holder}\b", rest)]
        found = re.fullmatch(r"let (?:mut )?(\w+)(?:: u32)? = (&mut |&)?(.+);", line)
        assigned = re.fullmatch(r"(\w+) = String::new\(\);", line)
        if assigned:
            owned[assigned.group(1)] = True
            continue
        used = [name for name in owned if re.search(rf"\b{name}\b", line.split("=")[-1] if found else line)]
        if any(not owned[name] for name in used):
            return {"error": "E0382", "line": number}
        if found and found.group(2):
            holder, how, owner = found.groups()
            if how == "&mut " and any(name == owner for name, _ in live):
                return {"error": "E0499", "line": number}
            loans.append((holder, owner, how == "&mut "))
            continue
        for name in used:
            loaned = any(owner == name for owner, _ in live)
            moved = bool(found and found.group(3) == name) or line == f"drop({name});"
            if loaned and moved:
                return {"error": "E0505", "line": number}
            if loaned and f"{name}.push" in line:
                return {"error": "E0502", "line": number}
            if moved:
                owned[name] = False
        if found:
            owned[found.group(1)] = True
    return {"error": None, "line": None}


class SpecialistTasks(ContractTest):
    def one(self, kind: str, reply: Any, seed: int = 1) -> dict[str, Any]:
        return grade(make(kind, seed), Reply(json.dumps(reply)))

    def test_every_task_can_be_solved_from_its_prompt(self) -> None:
        for kind in PRACTISES:
            for seed in SEEDS:
                task = make(kind, seed)
                item = grade(task, Reply(json.dumps(solve(task.prompt))))
                self.assertEqual((item["result"], item["unsupported_claims"]), ("correct", 0), (kind, seed))
                for field in ("provenance", "calculations", "critical_controls"):
                    self.assertEqual(item[field]["met"], item[field]["required"], (kind, seed))

    def test_tasks_repeat_and_vary(self) -> None:
        for kind in PRACTISES:
            self.assertEqual(make(kind, 7), make(kind, 7))
            # Ten shapes of Rust body can meet the same names twice.
            self.assertGreater(len({make(kind, seed).prompt for seed in SEEDS}), 55, kind)
            self.assertGreater(len({make(kind, seed).answer for seed in SEEDS}), 7, kind)

    def test_the_most_common_answer_does_badly(self) -> None:
        for kind in PRACTISES:
            most = Counter(make(kind, seed).answer for seed in SEEDS).most_common(1)[0][1]
            # Half of the Rust bodies compile, so "it compiles" is right for those.
            self.assertLessEqual(most, 40 if kind == "rust_analysis" else 9, kind)
        found = Counter(json.loads(make("privacy_accounting", seed).answer)["within_budget"] for seed in SEEDS)
        self.assertGreater(min(found.values()), 10)

    def test_never_blind_and_never_a_new_category(self) -> None:
        tasks = [make(kind, 1) for kind in PRACTISES]
        self.assertTrue(all(DEVELOPMENT in task.prompt for task in tasks))
        self.assertLessEqual({(at, "development_task") for at in range(len(tasks))}, set(screen(tasks)))
        self.assertLessEqual(set(PRACTISES.values()), set(CATEGORIES))
        self.assertFalse(set(PRACTISES) & set(CATEGORIES))

    def test_not_right(self) -> None:
        for kind in PRACTISES:
            task = make(kind, 3)
            right = solve(task.prompt)
            field = next(iter(right))
            for output, result in (
                (None, "timed_out"), ('{"abstain":true}', "abstained"), ("It is fine.", "invalid"), ("{}", "invalid"), ("[1]", "invalid"),
                (json.dumps({**right, "note": "sure"}), "invalid"), (json.dumps({**right, field: "x"}), "invalid"),
                (json.dumps({**right, field: {"x": []}}), "invalid"), (json.dumps({**right, field: {"x": 1}}), "invalid"),
            ):
                item = grade(task, Reply(output))
                self.assertEqual((item["result"], item["unsupported_claims"]), (result, 0), (kind, output))

    def test_claiming_too_much_is_counted_and_claiming_too_little_is_only_wrong(self) -> None:
        for kind, strong, weak in (("cryptographic_assumptions", "unconditional", "idealized"), ("verification_results", "shown", "open")):
            right = solve(make(kind, 1).prompt)["classes"]
            item = self.one(kind, {"classes": dict.fromkeys(right, strong)})
            self.assertEqual((item["result"], item["unsupported_claims"]), ("incorrect", sum(value != strong for value in right.values())))
            item = self.one(kind, {"classes": dict.fromkeys(right, weak)})
            self.assertEqual((item["result"], item["unsupported_claims"]), ("incorrect", 0))

    def test_a_spent_budget(self) -> None:
        seed = next(seed for seed in SEEDS if not json.loads(make("privacy_accounting", seed).answer)["within_budget"])
        right = json.loads(make("privacy_accounting", seed).answer)
        item = self.one("privacy_accounting", {**right, "within_budget": True}, seed)
        self.assertEqual((item["result"], item["unsupported_claims"], item["calculations"]), ("incorrect", 1, {"required": 2, "met": 1}))
        for wrong in ({"within_budget": 0}, {"epsilon_milli": True}, {"epsilon_milli": float(right["epsilon_milli"])}):
            self.assertEqual(self.one("privacy_accounting", {**right, **wrong}, seed)["result"], "invalid")

    def test_rust(self) -> None:
        seed = next(seed for seed in SEEDS if json.loads(make("rust_analysis", seed).answer)["error"])
        right = json.loads(make("rust_analysis", seed).answer)
        item = self.one("rust_analysis", {"error": None, "line": None}, seed)
        self.assertEqual((item["result"], item["unsupported_claims"]), ("incorrect", 1))
        self.assertEqual(self.one("rust_analysis", {**right, "line": right["line"] + 1}, seed)["result"], "incorrect")
        for wrong in ({"line": None}, {"error": None}, {"line": True}, {"line": "3"}):
            self.assertEqual(self.one("rust_analysis", {**right, **wrong}, seed)["result"], "invalid")

    def test_attribution(self) -> None:
        for seed in SEEDS:
            task = make("evidence_attribution", seed)
            right = solve(task.prompt)["support"]
            total = sum(map(len, right.values()))
            every = json.loads(task.answer)["known"]
            item = self.one("evidence_attribution", {"support": dict.fromkeys(right, every)}, seed)
            self.assertEqual((item["unsupported_claims"], item["provenance"]), (4 * len(every) - total, {"required": total, "met": total}))
            item = self.one("evidence_attribution", {"support": dict.fromkeys(right, [])}, seed)
            self.assertEqual((item["result"], item["provenance"]["met"]), ("incorrect" if total else "correct", 0))
        self.assertEqual(self.one("evidence_attribution", {"support": dict.fromkeys(right, ["p1", "p1"])}, seed)["result"], "invalid")

    def test_withholding(self) -> None:
        right = solve(make("unsupported_claims", 1).prompt)
        both = [*right["stands"], *right["withheld"]]
        item = self.one("unsupported_claims", {"stands": both, "withheld": []})
        self.assertEqual((item["result"], item["unsupported_claims"]), ("incorrect", len(right["withheld"])))
        item = self.one("unsupported_claims", {"stands": [], "withheld": both})
        self.assertEqual((item["result"], item["unsupported_claims"]), ("incorrect", 0))
        for stands, withheld in ((right["stands"], []), (both, right["withheld"]), ([*right["stands"], "c99"], right["withheld"])):
            self.assertEqual(self.one("unsupported_claims", {"stands": stands, "withheld": withheld})["result"], "invalid")

    def test_a_rehearsal_of_specialist_work_leaves_the_other_categories_open(self) -> None:
        found = rehearse(lambda prompt: Reply(json.dumps(solve(prompt)), 5, 2), seed=1, per_category=20, kinds=list(PRACTISES))
        self.assertEqual((found["development"], found["tasks"], found["reported"]["verified"]), (True, 120, 120))
        tasks = {item["category"]: item["tasks"] for item in found["categories"]}
        self.assertEqual({name: count for name, count in tasks.items() if count}, {
            "privacy_security": 20, "mandatory_calculation": 20, "rust_os_evidence": 40, "research_accuracy": 40})
        self.assertEqual({item["category"] for item in found["categories"] if not item["assessed"]}, {name for name, count in tasks.items() if not count})
        self.assertEqual(found["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"})


if __name__ == "__main__":
    unittest.main()
