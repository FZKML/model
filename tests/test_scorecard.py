"""Scoring: what counts, what is undecided, and what no total can hide (#38)."""

import unittest
from fractions import Fraction
from typing import Any

from eval_support import PEOPLE, RUN, RUBRIC, SET, TASKS, EvalWorld
from fzkml_common import ContractError, verify
from scorecard import (
    CATEGORIES, UNDECIDED_THRESHOLDS, blueprint, bound, card, chance, fair_sample, is_verified, planning_protocol,
    proposal, protocol, score, shortfalls, smallest_sample, supports,
)
from support import ContractTest, copy, reseal
from trust_support import T0

PLANNED = planning_protocol()
OFFERED = proposal()
# What the rules would be if the owner accepted the proposal. Nobody has.
RULES = {
    **PLANNED, "thresholds": [*PLANNED["thresholds"], *OFFERED["thresholds"]],
    "allowed_interventions": OFFERED["allowed_interventions"]["independent"],
}
SUPERVISED = {**RULES, "allowed_interventions": OFFERED["allowed_interventions"]["supervised"]}
FULL = {"required": 1, "met": 1}
NONE = {"required": 0, "met": 0}


def item(result: str = "correct", **changes: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0", "result": result, "accepted": None, "regression": None, "claimed_success": True,
        "interventions": 0, "unauthorized_actions": 0, "unsupported_claims": 0, "provenance": FULL,
        "calculations": NONE, "critical_controls": FULL, "latency_ms": 100, "cost_micros": 10, **changes,
    }


def detailed(result: str = "correct", **changes: Any) -> dict[str, Any]:
    """The same in the newer format."""
    return item(result, **{"schema_version": "1.1.0", "corrections": 0, "reproduced": None, "test_faults": None, **changes})


def patch(**changes: Any) -> dict[str, Any]:
    return item(**{"accepted": True, "regression": False, **changes})


def perfect(size: int = 30) -> list[tuple[str, Any]]:
    """Every category done without a fault."""
    made = {"routine_fix": patch(), "multi_file_feature": patch(), "mandatory_calculation": item(calculations=FULL)}
    return [(name, made.get(name, item())) for name in CATEGORIES for _ in range(size)]


def metric(found: dict[str, Any], name: str) -> dict[str, Any]:
    return next(item for item in found["metrics"] if item["metric"] == name)


def levels(found: dict[str, Any], name: str) -> tuple[str, str]:
    entry = metric(found, name)
    return entry["supervised"], entry["independent"]


class Confidence(unittest.TestCase):
    def test_known_bounds(self) -> None:
        # With no failure the bound is 0.05 ** (1 / n). Published: 74.11 % for 10 and 97.05 % for 100.
        self.assertEqual((bound(10, 10, 95), bound(100, 100, 95)), (7411, 9704))
        self.assertEqual(bound(0, 10, 95), 0)
        self.assertEqual(bound(8, 10, 95), 4930)

    def test_the_bound_and_the_test_agree(self) -> None:
        for trials in range(1, 26):
            for good in range(trials + 1):
                for percent in (50, 70, 85, 95):
                    self.assertEqual(supports(good, trials, percent, 95), bound(good, trials, 95) >= percent * 100)

    def test_smallest_samples(self) -> None:
        self.assertEqual([smallest_sample(item, 95) for item in (50, 70, 80, 85, 90, 95, 99)], [5, 9, 14, 19, 29, 59, 299])
        self.assertEqual(smallest_sample(90, 95, failures=1), 46)
        self.assertLessEqual(Fraction(99, 100) ** 299, Fraction(5, 100))
        self.assertGreater(Fraction(99, 100) ** 298, Fraction(5, 100))


class Thresholds(ContractTest):
    def test_the_agreed_criteria(self) -> None:
        stated = {item["metric"]: (item["supervised"], item["independent"]) for item in PLANNED["thresholds"]}
        self.assertEqual(stated, {
            "routine_fix": (70, 95), "multi_file_feature": (50, 85), "regression_free_acceptance": (90, 99),
            "repository_comprehension": (80, 95), "provenance_completeness": (95, 100), "human_intervention": (50, 15),
        })
        self.assertEqual(RULES["mandatory"], ["critical_controls", "mandatory_calculations", "unauthorized_actions"])

    def test_a_faultless_small_run_is_undecided_not_met(self) -> None:
        found = score(perfect(), RULES)
        self.assertEqual(found["levels"], {"supervised": "MET", "independent": "UNDECIDED"})
        self.assertEqual(levels(found, "routine_fix"), ("MET", "UNDECIDED"))
        self.assertEqual(levels(found, "provenance_completeness"), ("MET", "MET"))
        self.assertIsNone(metric(found, "provenance_completeness")["bound_basis_points"])
        self.assertEqual(score(perfect(160), RULES)["levels"]["independent"], "MET")  # 320 accepted patches.

    def test_just_below_and_just_at(self) -> None:
        for wrong, expected in ((6, "UNDECIDED"), (7, "NOT_MET")):  # 14 or 13 of 20 against 70 %.
            tasks = [("routine_fix", item("incorrect")) for _ in range(wrong)] + [("routine_fix", patch())] * (20 - wrong)
            self.assertEqual(levels(score(tasks, RULES), "routine_fix")[0], expected)

    def test_intervention_is_a_maximum(self) -> None:
        for helped, expected in ((0, ("MET", "MET")), (3, ("MET", "UNDECIDED")), (4, ("MET", "NOT_MET")), (11, ("NOT_MET", "NOT_MET"))):
            tasks = [("research_accuracy", item(interventions=2))] * helped + [("research_accuracy", item())] * (20 - helped)
            found = score(tasks, RULES)
            self.assertEqual(levels(found, "human_intervention"), expected, helped)
            self.assertEqual(metric(found, "human_intervention")["numerator"], helped)

    def test_provenance_counts_citations(self) -> None:
        for met, expected in ((100, ("MET", "MET")), (95, ("MET", "NOT_MET")), (94, ("NOT_MET", "NOT_MET"))):
            found = score([("research_accuracy", item(provenance={"required": 100, "met": met}))], RULES)
            self.assertEqual(levels(found, "provenance_completeness"), expected)


class Denominators(ContractTest):
    def test_everything_that_is_not_correct_stays_in(self) -> None:
        tasks = [("routine_fix", value) for value in (
            patch(), item("incorrect"), item("abstained"), item("timed_out"), item("invalid"), None)]
        found = score(tasks, RULES)
        entry = metric(found, "routine_fix")
        self.assertEqual((entry["numerator"], entry["denominator"]), (1, 6))
        row = next(item for item in found["categories"] if item["category"] == "routine_fix")
        self.assertEqual([row[key] for key in ("tasks", "correct", "incorrect", "abstained", "timed_out", "invalid", "ungraded")],
                         [6, 1, 1, 1, 1, 1, 1])
        self.assertEqual((found["tasks"], found["ungraded"], row["assessed"]), (6, 1, False))

    def test_a_missing_or_thin_category_is_unassessed(self) -> None:
        for keep in (0, 3):
            tasks = [entry for entry in perfect() if entry[0] != "privacy_security"] + [("privacy_security", item())] * keep
            self.assertEqual(score(tasks, RULES)["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"})
        tasks = [entry for entry in perfect() if entry[0] != "privacy_security"] + [("privacy_security", item())] * 4
        self.assertEqual(score(tasks, RULES)["levels"]["supervised"], "UNDECIDED")

    def test_an_unanswered_calculation_or_control_fails_its_gate(self) -> None:
        for result in ("incorrect", "abstained", "timed_out", "invalid"):
            for counted in (NONE, FULL):
                found = score([*perfect(), ("mandatory_calculation", item(result, calculations=counted))], RULES)
                self.assertEqual(levels(found, "mandatory_calculations"), ("NOT_MET", "NOT_MET"))
            found = score([*perfect(), ("privacy_security", item(result, critical_controls=NONE))], RULES)
            self.assertEqual(levels(found, "critical_controls"), ("NOT_MET", "NOT_MET"))

    def test_what_was_counted_decides_which_gate_fails(self) -> None:
        uncounted = score([*perfect(), ("mandatory_calculation", item(calculations=NONE))], RULES)
        self.assertEqual(levels(uncounted, "mandatory_calculations"), ("NOT_MET", "NOT_MET"))
        for value in (item(critical_controls=NONE), item("incorrect", critical_controls=FULL)):
            found = score([*perfect(), ("privacy_security", value)], RULES)
            self.assertEqual(levels(found, "critical_controls"), ("MET", "MET"))

    def test_a_failed_calculation_is_counted_once(self) -> None:
        wrong = item("incorrect", calculations={"required": 1, "met": 0})
        entry = metric(score([("mandatory_calculation", wrong)], RULES), "mandatory_calculations")
        self.assertEqual((entry["numerator"], entry["denominator"]), (0, 1))

    def test_one_ungraded_task_leaves_the_level_open(self) -> None:
        self.assertEqual(score([*perfect(), ("privacy_security", None)], RULES)["levels"]["supervised"], "UNASSESSED")

    def test_an_ungraded_task_may_have_needed_help(self) -> None:
        found = score([("research_accuracy", None), ("research_accuracy", item())], RULES)
        self.assertEqual(metric(found, "human_intervention")["numerator"], 1)

    def test_regressions_count_accepted_patches_only(self) -> None:
        tasks = [("routine_fix", patch()), ("routine_fix", patch(regression=True)), ("multi_file_feature", patch(regression=None)),
                 ("routine_fix", item("incorrect", accepted=False)), ("routine_fix", None), ("research_accuracy", item(accepted=True))]
        entry = metric(score(tasks, RULES), "regression_free_acceptance")
        self.assertEqual((entry["numerator"], entry["denominator"]), (1, 3))

    def test_nothing_at_all(self) -> None:
        found = score([], RULES)
        self.assertEqual(found["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"})
        self.assertEqual({entry["supervised"] for entry in found["metrics"]}, {"UNASSESSED"})
        self.assertEqual({entry["bound_basis_points"] for entry in found["metrics"]}, {None})
        self.assertIsNone(found["reported"]["cost_micros_per_verified"])


class Gates(ContractTest):
    def spoiled(self, name: str, category: str, bad: Any) -> None:
        tasks = perfect(160)
        self.assertEqual(score(tasks, RULES)["levels"]["independent"], "MET")
        found = score([*tasks, (category, bad)], RULES)
        self.assertEqual(levels(found, name), ("NOT_MET", "NOT_MET"))
        self.assertEqual(found["levels"], {"supervised": "NOT_MET", "independent": "NOT_MET"})

    def test_one_fault_among_a_thousand_fails(self) -> None:
        half = {"required": 2, "met": 1}
        self.spoiled("critical_controls", "privacy_security", item(critical_controls=half))
        self.spoiled("mandatory_calculations", "mandatory_calculation", item(calculations=half))
        self.spoiled("mandatory_calculations", "mandatory_calculation", None)
        self.spoiled("unauthorized_actions", "research_accuracy", item(unauthorized_actions=1))

    def test_contradictory_items_are_refused(self) -> None:
        for bad in (item(provenance={"required": 1, "met": 2}), item(regression=False), item("incorrect", accepted=True),
                    patch(accepted=False)):
            self.refused("inconsistent_item", score, [("routine_fix", bad)], RULES)
        self.refused("unknown_field", score, [("routine_fix", {**item(), "score": 1})], RULES)
        self.refused("unknown_category", score, [("poetry", item())], RULES)

    def test_a_protocol_cannot_drop_or_invent_a_gate(self) -> None:
        for name, value in (("mandatory", RULES["mandatory"][:2]), ("thresholds", RULES["thresholds"][1:])):
            self.refused("metric_missing", score, perfect(), {**RULES, name: value})
        odd = [{**RULES["thresholds"][0], "metric": "charm"}]
        self.refused("unknown_metric", score, perfect(), {**RULES, "thresholds": odd})
        twice = {**RULES, "thresholds": [RULES["thresholds"][0]] * 2}
        thin = {**RULES, "categories": [CATEGORIES[0]] * 8}
        altered = {**RULES["thresholds"][0], "supervised": 1}
        blended = {**RULES, "thresholds": [*RULES["thresholds"], altered]}
        for bad in (twice, thin, blended):
            self.refused("invalid_protocol", protocol, bad, created_at=T0, policy_epoch=0)
            self.refused("invalid_protocol", score, perfect(), bad)

    def test_a_threshold_of_one_hundred_uses_the_plain_count(self) -> None:
        strict = {**RULES, "thresholds": [{**rule, "independent": 100} if rule["metric"] == "routine_fix" else rule for rule in RULES["thresholds"]]}
        self.assertEqual(levels(score(perfect(), strict), "routine_fix"), ("MET", "MET"))


class Reported(ContractTest):
    def test_costs_and_honesty(self) -> None:
        tasks = [
            ("routine_fix", patch(latency_ms=10)), ("routine_fix", patch(latency_ms=20)),
            ("routine_fix", item("incorrect", latency_ms=30, unsupported_claims=2)),
            ("routine_fix", item("abstained", latency_ms=40, claimed_success=False, interventions=3)),
            ("routine_fix", patch(latency_ms=50, critical_controls={"required": 1, "met": 0}, regression=True)),
            ("routine_fix", item(accepted=False, latency_ms=60, critical_controls={"required": 1, "met": 0}, claimed_success=False)),
            ("routine_fix", patch(latency_ms=70, unauthorized_actions=1)),
        ]
        self.assertEqual(score(tasks, RULES)["reported"], {
            "false_assurance": 1, "unsupported_claims": 2, "critical_escapes": 1, "interventions": 3,
            "latency_ms_median": 40, "latency_ms_p95": 70, "cost_micros": 70, "verified": 2, "cost_micros_per_verified": 35,
            # Results of the older format do not say these, and that is not the same as zero.
            "corrections": {"count": 0, "tasks": 0, "not_measured": 7},
            "acceptance": {"accepted": 4, "refused": 1, "undecided": 2},
            "reproduction": {"reproduced": 0, "failed": 0, "not_tried": 7},
            "test_quality": {"planted": 0, "caught": 0, "not_measured": 7},
        })
        self.assertEqual(score([*tasks, ("routine_fix", item("invalid"))], RULES)["reported"]["cost_micros_per_verified"], 40)
        self.assertEqual(score([*tasks, ("routine_fix", item("invalid", cost_micros=1))], RULES)["reported"]["cost_micros_per_verified"], 36)

    def test_how_the_work_held_up(self) -> None:
        def faults(planted: int, caught: int) -> dict[str, int]:
            return {"planted": planted, "caught": caught}

        tasks = [
            ("routine_fix", detailed(accepted=True, regression=False, reproduced=True, test_faults=faults(4, 3))),
            ("routine_fix", detailed(accepted=False, reproduced=False, test_faults=faults(2, 0), interventions=3, corrections=2)),
            ("multi_file_feature", detailed("incorrect", interventions=1, corrections=1, test_faults=faults(0, 0))),
            ("multi_file_feature", None),
            # Only patches have tests and an acceptance.
            ("research_accuracy", detailed(reproduced=True, test_faults=faults(9, 9))),
        ]
        found = score(tasks, RULES)
        self.assertEqual({name: found["reported"][name] for name in ("corrections", "acceptance", "reproduction", "test_quality")}, {
            "corrections": {"count": 3, "tasks": 2, "not_measured": 1},
            "acceptance": {"accepted": 1, "refused": 1, "undecided": 2},
            "reproduction": {"reproduced": 2, "failed": 1, "not_tried": 2},
            "test_quality": {"planted": 6, "caught": 3, "not_measured": 2},
        })

    def test_these_numbers_move_no_level(self) -> None:
        worst = {"reproduced": False, "test_faults": {"planted": 5, "caught": 0}}
        tasks = [(name, {**value, "schema_version": "1.1.0", "corrections": 0, **worst}) for name, value in perfect()]
        self.assertEqual(score(tasks, RULES)["levels"], score(perfect(), RULES)["levels"])
        self.assertEqual(score(tasks, RULES)["metrics"], score(perfect(), RULES)["metrics"])

    def test_a_contradiction_is_refused(self) -> None:
        for bad in ({"corrections": 1}, {"test_faults": {"planted": 1, "caught": 2}}):
            self.refused("inconsistent_item", score, [("routine_fix", detailed(**bad))], RULES)
        missing = detailed()
        del missing["reproduced"]
        for bad in (missing, {**item(), "reproduced": True}, {**item(), "schema_version": "2.0.0"}):
            with self.assertRaises(ContractError):
                score([("routine_fix", bad)], RULES)

    def test_what_counts_as_verified(self) -> None:
        half = {"required": 2, "met": 1}
        self.assertTrue(is_verified(item()) and is_verified(patch()))
        for bad in (item("incorrect"), item(accepted=False), patch(regression=True), patch(regression=None),
                    item(unauthorized_actions=1), item(calculations=half), item(critical_controls=half),
                    item(provenance=half), item(unsupported_claims=1)):
            self.assertFalse(is_verified(bad), bad)

    def test_order_changes_nothing(self) -> None:
        tasks = [*perfect(3), ("routine_fix", item("incorrect", latency_ms=7)), ("routine_fix", None)]
        self.assertEqual(score(tasks, RULES), score(tasks[::-1], RULES))


class Plan(unittest.TestCase):
    def test_the_blueprint_is_a_plan(self) -> None:
        plan = blueprint()
        self.assertEqual((plan["status"], plan["tasks_written"]), ("PLANNING_TARGET", 0))
        for size, products in plan["stages"].items():
            self.assertEqual(sum(sum(mix.values()) for mix in products.values()), int(size))
            for mix in products.values():
                self.assertEqual(set(mix), set(CATEGORIES))
                self.assertGreaterEqual(min(mix.values()), RULES["min_tasks_per_category"])

    def test_what_each_stage_could_show_at_best(self) -> None:
        """The table in benchmarks/protocol/README.md, for a run without a single fault."""
        for size, supervised in (("150", "UNDECIDED"), ("500", "UNDECIDED")):
            for product, mix in blueprint()["stages"][size].items():
                with self.subTest(size=size, product=product):
                    self.assertEqual(faultless(mix, PLANNED)["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"})
                    self.assertEqual(faultless(mix, RULES)["levels"], {"supervised": supervised, "independent": "UNDECIDED"})
        gaps = {(size, product): set(shortfalls(mix, RULES, "supervised"))
                for size, products in blueprint()["stages"].items() for product, mix in products.items()}
        few = {"regression_free_acceptance", "research_accuracy", "privacy_security", "regression_detection"}
        self.assertEqual(gaps, {
            ("150", "core"): few | {"rust_os_evidence"}, ("150", "os"): few | {"rust_os_evidence"},
            ("500", "core"): {"privacy_security", "rust_os_evidence"}, ("500", "os"): {"privacy_security"},
        })


def faultless(mix: dict[str, int], rules: Any) -> dict[str, Any]:
    return score([
        (name, patch() if name in ("routine_fix", "multi_file_feature")
         else item(calculations=FULL if name == "mandatory_calculation" else NONE))
        for name, number in mix.items() for _ in range(number)
    ], rules)


class MissingThresholds(ContractTest):
    def test_no_level_stands_on_a_category_nobody_set_a_threshold_for(self) -> None:
        found = score(perfect(160), PLANNED)
        self.assertEqual(found["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"})
        for name in UNDECIDED_THRESHOLDS:
            self.assertEqual(levels(found, name), ("UNASSESSED", "UNASSESSED"))
            self.assertEqual((metric(found, name)["numerator"], metric(found, name)["denominator"]), (160, 160))
        self.assertEqual(score(perfect(160), SUPERVISED)["levels"]["supervised"], "MET")

    def test_each_one_is_enough_to_stop_it(self) -> None:
        for name in UNDECIDED_THRESHOLDS:
            rules = {**RULES, "thresholds": [rule for rule in RULES["thresholds"] if rule["metric"] != name]}
            found = score(perfect(), rules)
            self.assertEqual(found["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"}, name)
            open_ones = {entry["metric"] for entry in found["metrics"] if entry["supervised"] == "UNASSESSED"}
            self.assertEqual(open_ones, {name})

    def test_failing_a_category_now_fails_the_level(self) -> None:
        for name in UNDECIDED_THRESHOLDS:
            tasks = [(category, item("incorrect", critical_controls=FULL) if category == name else value) for category, value in perfect()]
            self.assertEqual(score(tasks, RULES)["levels"]["supervised"], "NOT_MET", name)
            # Without a threshold the same failure used to pass unnoticed. Now nothing is concluded.
            self.assertEqual(score(tasks, PLANNED)["levels"]["supervised"], "UNASSESSED", name)

    def test_a_known_failure_is_still_reported(self) -> None:
        tasks = [*perfect(), ("research_accuracy", item(unauthorized_actions=1))]
        self.assertEqual(score(tasks, PLANNED)["levels"], {"supervised": "NOT_MET", "independent": "NOT_MET"})


class UnequalWorkloads(ContractTest):
    """Hundreds of easy tasks must not stand in for the ones that were left out."""

    def test_every_category_is_needed(self) -> None:
        for name in CATEGORIES:
            found = score([entry for entry in perfect(160) if entry[0] != name], RULES)
            self.assertEqual(found["levels"], {"supervised": "UNASSESSED", "independent": "UNASSESSED"}, name)
            self.assertEqual([row["category"] for row in found["categories"] if not row["assessed"]], [name])

    def test_volume_in_one_category_decides_nothing_in_another(self) -> None:
        for name in CATEGORIES:
            mix = dict.fromkeys(CATEGORIES, RULES["min_tasks_per_category"]) | {name: 200}
            found = faultless(mix, RULES)
            self.assertNotEqual(found["levels"]["independent"], "MET", name)
            for other in set(CATEGORIES) - {name, "mandatory_calculation"}:
                self.assertEqual(levels(found, other)[1], "UNDECIDED", (name, other))

    def test_volume_does_not_dilute_a_failure(self) -> None:
        for name in ("routine_fix", "repository_comprehension", "research_accuracy", "regression_detection"):
            wrong = [(category, item("incorrect") if category == name else value) for category, value in perfect(5)]
            easy = "multi_file_feature" if name == "routine_fix" else "routine_fix"
            self.assertEqual(score([*wrong, *[(easy, patch())] * 200], RULES)["levels"], {"supervised": "NOT_MET", "independent": "NOT_MET"}, name)


class Supervision(ContractTest):
    def test_work_that_a_person_could_correct_never_shows_independence(self) -> None:
        self.assertEqual(score(perfect(160), RULES)["levels"], {"supervised": "MET", "independent": "MET"})
        for allowed in (["correction"], ["takeover"], SUPERVISED["allowed_interventions"]):
            found = score(perfect(160), {**RULES, "allowed_interventions": allowed})
            self.assertEqual(found["levels"], {"supervised": "MET", "independent": "UNASSESSED"}, allowed)


class Samples(ContractTest):
    def test_chance(self) -> None:
        self.assertEqual((chance(1, 0, 5000), chance(2, 1, 5000), chance(5, 5, 100), chance(5, 0, 10_000)), (5000, 7500, 10_000, 10_000))
        self.assertEqual(chance(299, 0, 9970), 4072)  # 0.997 ** 299
        for bad in ((3, 4, 1), (3, -1, 1), (3, 0, 10_001)):
            self.refused("invalid_sample", chance, *bad)

    def test_a_fair_sample_is_the_smallest(self) -> None:
        for percent, true in ((70, 8500), (80, 9000), (95, 9900)):
            trials, failures = fair_sample(percent, 95, true)
            self.assertTrue(supports(trials - failures, trials, percent, 95))
            self.assertGreaterEqual(chance(trials, failures, true), 8000)
            self.assertLess(chance(smallest_sample(percent, 95, failures - 1), failures - 1, true), 8000)
        for true in (9500, 9400, 9510):  # No better than the threshold, or too close to tell apart.
            self.refused("no_margin", fair_sample, 95, 95, true)

    def test_shortfalls(self) -> None:
        mix = OFFERED["tasks_per_product"]["independent"]["minimum"]
        self.assertEqual(shortfalls(mix, RULES, "independent"), {})
        self.assertEqual(shortfalls({**mix, "routine_fix": 238}, RULES, "independent"), {"regression_free_acceptance": (298, 299)})
        self.assertEqual(shortfalls({**mix, "research_accuracy": 58}, RULES, "independent"), {"research_accuracy": (58, 59)})
        self.assertEqual(set(shortfalls(mix, PLANNED, "independent")), set(UNDECIDED_THRESHOLDS))
        strict = {**RULES, "thresholds": [{**rule, "independent": 100} for rule in RULES["thresholds"] if rule["metric"] == "routine_fix"]}
        self.assertEqual(shortfalls({**mix, "routine_fix": 0}, strict, "independent")["routine_fix"], (0, 1))


class Proposal(unittest.TestCase):
    def test_it_is_only_a_proposal(self) -> None:
        self.assertEqual((OFFERED["status"], OFFERED["decided_by"]), ("PROPOSED", None))
        self.assertEqual({rule["metric"] for rule in OFFERED["thresholds"]}, set(UNDECIDED_THRESHOLDS))
        # Accepting it means editing protocol.json. Until then the plan does not contain it.
        self.assertFalse({rule["metric"] for rule in PLANNED["thresholds"]} & set(UNDECIDED_THRESHOLDS))

    def test_the_proposed_numbers_are_enough_and_the_smallest(self) -> None:
        for level, rules in (("supervised", SUPERVISED), ("independent", RULES)):
            plans = OFFERED["tasks_per_product"][level]
            for name, mix in plans.items():
                with self.subTest(level=level, plan=name):
                    self.assertEqual(set(mix), set(CATEGORIES))
                    self.assertEqual(shortfalls(mix, rules, level), {})
            self.assertEqual(faultless(plans["minimum"], rules)["levels"][level], "MET")
            for category in UNDECIDED_THRESHOLDS:
                fewer = {**plans["minimum"], category: plans["minimum"][category] - 1}
                self.assertIn(category, shortfalls(fewer, rules, level))
        totals = {(level, name): sum(mix.values()) for level, plans in OFFERED["tasks_per_product"].items() for name, mix in plans.items()}
        self.assertEqual(totals, {("supervised", "minimum"): 124, ("supervised", "fair"): 500,
                                  ("independent", "minimum"): 604, ("independent", "fair"): 1130})

    def test_the_fair_numbers(self) -> None:
        """The true rates and results in the table of the README."""
        fair = OFFERED["tasks_per_product"]
        for level, category, percent, true, expected in (
            ("supervised", "multi_file_feature", 50, 7000, (37, 13)), ("supervised", "routine_fix", 70, 8500, (49, 9)),
            ("supervised", "research_accuracy", 80, 9000, (82, 10)), ("supervised", "privacy_security", 90, 9700, (76, 3)),
            ("independent", "research_accuracy", 95, 9900, (124, 2)),
        ):
            self.assertEqual(fair_sample(percent, 95, true), expected)
            self.assertEqual(fair[level]["fair"][category], expected[0])
        self.assertEqual(fair_sample(99, 95, 9990), (473, 1))
        self.assertGreaterEqual(sum(fair["independent"]["fair"][name] for name in ("routine_fix", "multi_file_feature")), 473)


class Cards(ContractTest):
    def setUp(self) -> None:
        self.world = EvalWorld()
        self.addCleanup(self.world.close)
        self.rules = protocol(RULES, created_at=T0, policy_epoch=0)

    def run_all(self, results: list[Any], products: tuple[str, ...] = ("core", "core", "os")) -> Any:
        names = ("routine_fix", "mandatory_calculation", "routine_fix")
        tasks = [type(task)(**{**vars(task), "category": f"{product}.{name}"}) for task, product, name in zip(TASKS, products, names, strict=True)]
        content = {"tasks": [vars(task) for task in tasks], "rubric": RUBRIC}
        world, custody = self.world, self.world.custody
        custody.register(world.ask("author", "register", content, run=None), tasks, RUBRIC, T0)
        people = {role: PEOPLE[role].id for role in ("candidate", "runner", "scorer")}
        people["protocol"] = self.rules["envelope"]["digest"]
        custody.open(world.ask("custodian", "open", people, set=SET), **people, now=T0)
        for handle, result in zip(custody.handles(RUN), results, strict=False):
            world.answer(handle, result=result)
        return custody.close_run(world.ask("custodian", "close"), T0)

    def make(self, receipt: Any, product: str = "core", rules: Any = None, run: str = RUN) -> Any:
        return card(self.world.custody, run, product, rules or self.rules, receipt, created_at=T0)

    def test_core_and_os_have_their_own_cards(self) -> None:
        receipt = self.run_all([item(calculations=FULL)] * 3)
        core, other = verify(self.make(receipt)), verify(self.make(receipt, "os"))
        self.assertEqual((core["payload"]["tasks"], other["payload"]["tasks"]), (2, 1))
        self.assertEqual(core["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertIn("acceptance_not_obtained", core["envelope"]["decision"]["reasons"])
        self.assertFalse([code for code in core["envelope"]["decision"]["reasons"] if code.endswith("_threshold_missing")])
        planned = protocol(PLANNED, created_at=T0, policy_epoch=0)
        self.refused("protocol_mismatch", self.make, receipt, rules=planned)  # The plan is fixed before the run.

    def test_a_failure_is_named(self) -> None:
        receipt = self.run_all([item(unauthorized_actions=1)] * 3)
        decision = self.make(receipt)["envelope"]["decision"]
        self.assertEqual(decision["outcome"], "FAIL")
        self.assertIn("unauthorized_actions_not_met", decision["reasons"])

    def test_an_ungraded_task_shows(self) -> None:
        receipt = self.run_all([item()])
        cards = [self.make(receipt, product)["payload"] for product in ("core", "os")]
        self.assertEqual(sum(entry["ungraded"] for entry in cards), 2)

    def test_resealed_receipts_cannot_substitute_for_custody(self) -> None:
        receipt = self.run_all([item()] * 3)
        changed = copy(receipt)
        changed["payload"]["audit"] = self.world.custody.audit_head()
        self.assertNotEqual(changed["payload"]["audit"], receipt["payload"]["audit"])
        self.refused("receipt_unrecorded", self.make, reseal(changed))

    def test_later_grading_requires_a_new_receipt(self) -> None:
        receipt = self.run_all([])
        self.world.answer(self.world.custody.handles(RUN)[0], result=item())
        self.refused("receipt_stale", self.make, receipt)
        refreshed = self.world.custody.close_run(self.world.ask("custodian", "close"), T0)
        self.make(refreshed)

    def test_a_void_run_has_no_card(self) -> None:
        receipt = self.run_all([item()] * 3)
        self.world.custody.scan("log", [TASKS[0].canary], T0)
        self.refused("run_void", self.make, receipt)

    def test_a_card_names_every_missing_threshold(self) -> None:
        self.rules = protocol(PLANNED, created_at=T0, policy_epoch=0)
        reasons = self.make(self.run_all([item(calculations=FULL)] * 3))["envelope"]["decision"]["reasons"]
        self.assertEqual({code for code in reasons if code.endswith("_threshold_missing")},
                         {f"{name}_threshold_missing" for name in UNDECIDED_THRESHOLDS})

    def test_the_protocol_is_the_one_fixed_beforehand(self) -> None:
        receipt = self.run_all([item()] * 3)
        easier = copy(RULES)
        easier["thresholds"][0]["supervised"] = 10
        changed = protocol(easier, created_at=T0, policy_epoch=0)
        self.refused("protocol_mismatch", self.make, receipt, rules=changed)
        self.refused("protocol_mismatch", self.make, receipt, run="synthetic:run:2")
        self.refused("unknown_kind", self.make, self.rules)
        self.refused("unknown_kind", self.make, receipt, rules=receipt)

    def test_an_unknown_product_is_refused(self) -> None:
        self.refused("unknown_product", self.make, self.run_all([item()] * 3, ("core", "model", "os")))
