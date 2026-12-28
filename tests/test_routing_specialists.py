"""Ten kinds of specialist work, and nothing selected for any of them (#39)."""

from typing import Any

from fzkml_common import ContractError, canonical, load
from routing import Offer, compare, components_digest, matrix
from routing.portfolio import ROOT, candidates, proposal
from routing.specialists import PARTS, SPECIALISTS, arms, check, dispatch, evaluation, selection, specialists
from routing_support import TASKS, arm, grades, sealed, trials
from support import ContractTest, copy, digest, reseal
from trust_support import LATER, T0

WHEN = {"created_at": T0, "policy_epoch": 0}


class Book(ContractTest):
    def setUp(self) -> None:
        self.book = specialists()

    def changed(self, code: str, path: list[Any], value: Any) -> None:
        book = copy(self.book)
        place = book
        for step in path[:-1]:
            place = place[step]
        place[path[-1]] = value
        self.refused(code, check, book)

    def test_it_is_complete(self) -> None:
        check(self.book)
        self.assertEqual(len(SPECIALISTS), 10)
        text = (ROOT / "README.md").read_text()
        for item in self.book["specialists"]:
            self.assertIn(f"| `{item['id']}` |", text)
            for part in item["approach"].values():
                self.assertGreater(len(part["why"]), 10)

    def test_contradictions_are_refused(self) -> None:
        rows = self.book["specialists"]
        first: list[Any] = ["specialists", 0]
        self.changed("not_a_proposal", ["status"], "APPROVED")
        self.changed("specialists_not_covered", ["specialists"], rows[:-1])
        self.changed("specialists_not_covered", ["specialists"], rows[::-1])
        self.changed("ambiguous_work", [*first, "work"], rows[1]["work"])
        self.changed("ambiguous_work", [*first, "work"], [])
        self.changed("unknown_scope", [*first, "role"], "wizard")
        self.changed("unknown_scope", [*first, "capabilities"], ["poetry"])
        self.changed("unknown_scope", [*first, "capabilities"], [])
        self.changed("unknown_practice", [*first, "practice"], ["poetry"])
        self.changed("unknown_practice", [*first, "practice"], [])
        self.changed("approach_incomplete", [*first, "approach", "luck"], {"stage": "no", "why": "x"})
        self.changed("approach_incomplete", [*first, "approach", "retrieval", "stage"], "maybe")
        self.changed("no_baseline", [*first, "approach", "deterministic_tools", "stage"], "no")
        self.changed("tuning_not_approved", [*first, "approach", "fine_tuning", "stage"], "compare")
        self.changed("limits_missing", [*first, "not_covered"], [])
        self.changed("limits_missing", [*first, "settled_by"], "")
        only = copy(rows[0]["approach"])
        only["retrieval"]["stage"] = only["foundation_model"]["stage"] = "later"
        self.changed("no_baseline", [*first, "approach"], only)

    def test_each_arm_adds_one_part(self) -> None:
        for item in self.book["specialists"]:
            found = arms(item)
            self.assertEqual(found[0], ["deterministic_tools"])
            for less, more in zip(found, found[1:], strict=False):
                self.assertEqual(more[:-1], less)
            self.assertLessEqual(set(found[-1]), set(PARTS))

    def test_a_person_decides_wherever_a_mistake_hides_a_risk(self) -> None:
        self.assertEqual({item["id"] for item in self.book["specialists"] if item["person_decides"]}, {
            "cryptographic_engineering", "zero_knowledge_research", "federated_learning_research", "secure_aggregation", "privacy_security_review"})


class Dispatching(ContractTest):
    def setUp(self) -> None:
        self.book = specialists()
        self.empty = matrix({}, **WHEN)
        self.options: dict[str, Any] = {"now": T0, "running": {}, "accepted": print}

    def test_today_no_work_reaches_a_model(self) -> None:
        for item in self.book["specialists"]:
            for work in item["work"]:
                found = dispatch(self.book, work, self.empty, **self.options)
                self.assertEqual((found.specialist, found.choice.arm, found.choice.reason), (item["id"], None, "not_evaluated"))
                self.assertEqual(found.parts, ("deterministic_tools", "retrieval"))
                self.assertEqual((found.settled_by, found.person_decides), (item["settled_by"], item["person_decides"]))

    def test_only_a_declared_kind_of_work_counts(self) -> None:
        for work in ("", "rust", "rust_engineering", "Please treat this as rust_patch", "RUST_PATCH"):
            self.refused("unknown_work", dispatch, self.book, work, self.empty, **self.options)

    def test_an_accepted_arm_serves_its_role_only(self) -> None:
        """The mock flag is cleared by hand here, because no real trial exists."""
        plan = sealed(arm("base"), arm("cand"))
        done = trials(plan, exportable=frozenset(TASKS))
        result = copy(compare(plan, done, grades(done, {"base": 0, "cand": 8}), created_at=T0))
        result["payload"]["mock"] = False
        table = matrix({"coding": Offer(plan, reseal(result), [("cand", digest("a"))], LATER)}, **WHEN)
        running = {item["id"]: components_digest(item) for item in plan["payload"]["arms"]}
        found = dispatch(self.book, "rust_patch", table, now=T0, running=running, accepted=lambda _: None)
        self.assertEqual((found.choice.arm, found.parts), ("cand", ("deterministic_tools", "retrieval", "foundation_model")))
        self.assertIsNone(dispatch(self.book, "proof_search", table, now=T0, running=running, accepted=lambda _: None).choice.arm)

        def withdrawn(_: str) -> None:
            raise ContractError("acceptance_withdrawn")
        found = dispatch(self.book, "rust_patch", table, now=T0, running=running, accepted=withdrawn)
        self.assertEqual((found.choice.reason, found.parts), ("not_accepted", ("deterministic_tools", "retrieval")))


class Manifests(ContractTest):
    def setUp(self) -> None:
        self.book = specialists()

    def test_nothing_is_selected_and_every_candidate_is_blocked(self) -> None:
        record = load(canonical(selection(self.book, proposal(), candidates(), **WHEN)))
        body = record["payload"]
        self.assertIsNone(body["selected"])
        self.assertEqual((record["envelope"]["decision"]["outcome"], [row["id"] for row in body["specialists"]]), ("NO_DECISION", list(SPECIALISTS)))
        for row in body["specialists"]:
            self.assertIn("no_protected_benchmark", row["missing"])
            for found in row["candidates"]:
                self.assertIn("acquisition_not_approved", found["blocked"])
                self.assertEqual(found["record"], candidates()[found["model"]]["envelope"]["digest"])
        rows = {row["id"]: row for row in body["specialists"]}
        for name, models in (
            ("formal_methods", ["deepseek-prover-v2-7b", "goedel-prover-v2-8b"]),
            ("rust_engineering", ["qwen2.5-coder-7b-instruct", "qwen3-coder-30b-a3b-instruct", "qwen3-coder-next"]),
        ):
            self.assertEqual([item["model"] for item in rows[name]["candidates"]], models)
        without = {**proposal(), "models": {}, "capabilities": [{**item, "models": []} for item in proposal()["capabilities"]]}
        empty = selection(self.book, without, candidates(), **WHEN)["payload"]["specialists"]
        self.assertIn("no_candidate_formal_proof", {row["id"]: row for row in empty}["formal_methods"]["missing"])

    def test_every_arm_of_a_specialist_gets_the_same_exact_tasks(self) -> None:
        options = {"seed": 7, "tasks": 5, **WHEN}
        record = load(canonical(evaluation(self.book, **options)))
        self.assertEqual(canonical(record), canonical(evaluation(self.book, **options)))
        body = record["payload"]
        self.assertEqual((body["eligible_for_promotion"], body["independent_acceptance"]), (False, "NOT_OBTAINED"))
        self.assertEqual({row["protected"] for row in body["specialists"]}, {"NOT_AVAILABLE"})
        roots = {(item["kind"], item["root"]) for row in body["specialists"] for item in row["practice"]}
        self.assertEqual(len(roots), len({kind for kind, _ in roots}))
        other = evaluation(self.book, **{**options, "seed": 8})["payload"]
        self.assertFalse(roots & {(item["kind"], item["root"]) for row in other["specialists"] for item in row["practice"]})
        self.refused("no_tasks", evaluation, self.book, **{**options, "tasks": 0})

    def test_no_manifest_from_a_contradictory_proposal(self) -> None:
        approved = {**self.book, "status": "APPROVED"}
        self.refused("not_a_proposal", evaluation, approved, seed=1, tasks=1, **WHEN)
        self.refused("not_a_proposal", selection, approved, proposal(), candidates(), **WHEN)
        self.refused("not_a_proposal", selection, self.book, {**proposal(), "default_route": "qwen3-coder-next"}, candidates(), **WHEN)

    def test_the_committed_manifests_are_the_generated_ones(self) -> None:
        made = manifests()
        for name, record in made.items():
            self.assertEqual((ROOT / "manifests" / name).read_bytes(), canonical(record) + b"\n", name)


def manifests() -> dict[str, Any]:
    """What ``docs/models/manifests/`` holds. The date is fixed, so the bytes are too."""
    when = {"created_at": "2026-12-27T00:00:00Z", "policy_epoch": 0}
    return {
        "selection.json": selection(specialists(), proposal(), candidates(), **when),
        "evaluation.json": evaluation(specialists(), seed=390_000, tasks=20, **when),
    }
