"""What a planned evaluation could show (#172)."""

from fractions import Fraction

from planning_support import BOUND, EARLY, PLANNED, cell, plan, records
from routing_support import sealed
from support import ContractTest

from evaluation_planning import (
    account, allocate, assess, bind, capability_families, collapse, formal_proposal, interval, paired, paired_sample, sizes, stages, thresholds,
)
from evaluation_planning.planner import FORMAL
from fzkml_common import canonical, load, sha256
from readiness import CRITERIA
from scorecard import planning_protocol, proposal, supports


def accepted():
    """As if the owner had accepted every proposal. Only a test may say so."""
    return {name: {**rule, "status": "decided"} for name, rule in thresholds().items()}


def at_most(misses, trials, rate):
    """P(at most this many misses), step by step instead of with the binomial formula that the module uses."""
    chances = [Fraction(1)] + [Fraction(0)] * misses
    for _ in range(trials):
        chances = [
            chances[n] * (1 - rate) + (chances[n - 1] * rate if n else 0) for n in range(misses + 1)
        ]
    return sum(chances)


def level(report, product="core", name="supervised"):
    return next(row for row in report["levels"] if (row["product"], row["level"]) == (product, name))


def state(report, metric, product="core", name="supervised"):
    return next(row["state"] for row in report["rows"] if (row["product"], row["level"], row["metric"]) == (product, name, metric))


class Sizes(ContractTest):
    def test_published_examples(self):
        self.assertEqual((sizes(95, 95)[0], sizes(99, 95)[0]), (59, 299))
        # By hand: 0.95^59 = 0.0485 and 0.95^58 = 0.0510. 0.99^299 = 0.0495 and 0.99^298 = 0.0500 (just above).
        for percent, count in ((95, 59), (99, 299)):
            self.assertLessEqual(percent**count * 100, 5 * 100**count)
            self.assertGreater(percent ** (count - 1) * 100, 5 * 100 ** (count - 1))

    def test_each_failure_costs_more(self):
        for percent in (50, 80, 90, 95, 99):
            found = sizes(percent, 95)
            self.assertEqual(found, sorted(set(found)))
            for failures, trials in enumerate(found):
                self.assertTrue(supports(trials - failures, trials, percent, 95))
                self.assertFalse(supports(trials - 1 - failures, trials - 1, percent, 95))

    def test_a_second_calculation_gives_the_same_sizes(self):
        for percent in (50, 80, 90, 95):
            for misses, trials in enumerate(sizes(percent, 95)):
                rate = Fraction(100 - percent, 100)
                self.assertLessEqual(at_most(misses, trials, rate), Fraction(5, 100))
                self.assertGreater(at_most(misses, trials - 1, rate), Fraction(5, 100))

    def test_certainty_has_no_sample(self):
        for percent in (0, 100):
            self.refused("no_sample_shows_this", sizes, percent, 95)


class Thresholds(ContractTest):
    def test_a_proposal_is_never_taken_for_a_decision(self):
        status = {name: rule["status"] for name, rule in thresholds().items()}
        self.assertEqual({name for name, how in status.items() if how == "proposed"}, {
            *FORMAL, *(rule["metric"] for rule in proposal()["thresholds"])})
        self.assertEqual((formal_proposal()["status"], formal_proposal()["decided_by"]), ("PROPOSED", None))

    def test_a_full_plan_still_waits_for_the_owner(self):
        report = assess(plan())
        self.assertEqual((level(report)["state"], level(report)["short"], len(level(report)["not_accepted"])), ("threshold_not_accepted", [], 8))
        self.assertEqual(level(assess(plan(), rules=accepted()))["state"], "can_be_shown")
        self.assertEqual(level(assess(plan(), rules=accepted()), name="independent")["state"], "cannot_be_shown")

    def test_a_missing_threshold_stops_the_level(self):
        rules = accepted()
        del rules["privacy_security"]
        report = assess(plan("independent", 3), rules=rules)
        self.assertEqual((level(report)["state"], level(report)["short"]), ("cannot_be_shown", ["privacy_security"]))
        self.refused("threshold_missing", allocate, "supervised", 0, rules)


class Plans(ContractTest):
    def test_the_smallest_plan_agrees_with_the_older_one(self):
        for name in ("supervised", "independent"):
            older = {key: count for key, count in proposal()["tasks_per_product"][name]["minimum"].items() if key != "mandatory_calculation"}
            newer = {key: count for key, count in allocate(name).items() if key not in FORMAL}
            self.assertEqual(sum(newer.values()), sum(older.values()))

    def test_one_family_less_is_too_few(self):
        for name in ("supervised", "independent"):
            full = plan(name)
            self.assertEqual(level(assess(full, rules=accepted()), name=name)["short"], [])
            for at in range(len(full) // 2):
                cells = [{**row, "families": row["families"] - (at == n), "tasks": row["tasks"] - (at == n)} for n, row in enumerate(full)]
                self.assertIn(full[at]["metric"], [*level(assess(cells, rules=accepted()), name=name)["short"], "routine_fix"])
                self.assertNotEqual(level(assess(cells, rules=accepted()), name=name)["short"], [])

    def test_core_never_helps_os(self):
        report = assess(plan("independent", products=("core",)), rules=accepted())
        self.assertEqual((level(report, "core", "independent")["state"], level(report, "os")["state"]), ("can_be_shown", "cannot_be_shown"))
        self.assertEqual(state(report, "research_accuracy", "os"), "empty")

    def test_tasks_of_one_family_are_one_unit(self):
        self.assertEqual(state(assess([cell("research_accuracy", 5, tasks=500)]), "research_accuracy"), "underpowered")
        self.assertEqual(state(assess([cell("research_accuracy", 14)]), "research_accuracy"), "only_without_failure")
        self.assertEqual(state(assess([cell("research_accuracy", 22)]), "research_accuracy"), "possible")

    def test_practice_and_exposed_tasks_never_count(self):
        for source in ("practice", "exposed"):
            report = assess([cell("research_accuracy", 500, source=source)])
            self.assertEqual((state(report, "research_accuracy"), report["tasks"][source]), ("empty", 500))
            self.assertEqual({row["units"] for item in report["capabilities"] for row in item["metrics"]}, {0})

    def test_patches_and_help_are_counted_over_all_their_tasks(self):
        report = assess([cell("routine_fix", 200), cell("multi_file_feature", 99), cell("mandatory_calculation", 1)])
        rows = {row["metric"]: row["units"] for row in report["rows"] if (row["product"], row["level"]) == ("core", "independent")}
        self.assertEqual((rows["regression_free_acceptance"], rows["human_intervention"]), (299, 300))
        self.assertEqual(state(report, "regression_free_acceptance", name="independent"), "only_without_failure")

    def test_a_ceiling_is_the_other_side_of_a_floor(self):
        row = next(row for row in assess([])["rows"] if (row["level"], row["metric"]) == ("independent", "human_intervention"))
        self.assertEqual((row["threshold"], row["needed"]), (15, sizes(85, 95)))

    def test_a_budget_never_lowers_a_target(self):
        small = assess(plan(), budget_tasks=10, minutes_per_task=6)
        self.assertEqual(small["budget"], {"tasks": 10, "within": False, "grading_minutes": 2400})
        self.assertEqual(small["rows"], assess(plan(), budget_tasks=400)["rows"])
        self.assertEqual(assess(plan(), budget_tasks=400)["budget"]["within"], True)
        self.assertEqual(assess(plan())["budget"], {"tasks": None, "within": None, "grading_minutes": None})

    def test_all_or_none_controls_have_no_percentage(self):
        report = assess(plan())
        self.assertEqual(report["all_or_none"], ["critical_controls", "mandatory_calculations", "unauthorized_actions"])
        self.assertFalse(set(report["all_or_none"]) & {row["metric"] for row in report["rows"]})
        self.assertEqual(report["grants"], "nothing")

    def test_order_does_not_matter_and_bad_cells_are_refused(self):
        self.assertEqual(assess(plan()), assess(reversed(plan())))
        self.refused("cell_repeated", assess, [cell("routine_fix", 1), cell("routine_fix", 2)])
        for change in ({"product": "both"}, {"metric": "average"}, {"source": "evaluator"}, {"capability": "everything"}):
            self.refused("unknown_cell", assess, [cell("routine_fix", 1) | change])
        for change in ({"families": 3, "tasks": 2}, {"families": -1}, {"families": 0, "tasks": 2}):
            self.refused("invalid_family_count", assess, [cell("routine_fix", 1) | change])
        self.refused("unknown_level", allocate, "team")
        self.refused("unknown_level", allocate, "supervised", 4)


class Families(ContractTest):
    def test_a_family_is_as_good_as_its_worst_task(self):
        found = collapse([("a", "correct"), ("a", "correct"), ("b", "correct"), ("b", "abstained"), ("c", "null"), ("d", "incorrect"),
                          ("e", "correct"), ("e", "ungraded"), ("f", "ungraded"), ("f", "incorrect")])
        self.assertEqual(found, {"units": 6, "good": 1, "failed": 4, "ungraded": 1})
        self.assertEqual(collapse([]), {"units": 0, "good": 0, "failed": 0, "ungraded": 0})
        self.refused("unknown_result", collapse, [("a", "passed")])

    def test_copies_of_one_task_prove_nothing(self):
        found = collapse([("a", "correct")] * 59)
        self.assertFalse(supports(found["good"], found["units"], 95, 95))


class Capabilities(ContractTest):
    def test_each_capability_needs_its_own_families(self):
        needs = capability_families("supervised")
        self.assertEqual(set(needs), set(formal_proposal()["capabilities"]))
        self.assertEqual(needs["formal_methods"], {
            "formal_checked_statement": 14, "formal_assumptions": 29, "formal_correspondence": 14, "formal_unsupported_claims": 29})
        self.assertEqual(sum(sum(row.values()) for row in capability_families("independent").values()), 1081)
        self.refused("unknown_level", capability_families, "team")

    def test_another_capability_does_not_help(self):
        cells = [cell("research_accuracy", 14, capability="literature_retrieval")]
        report = assess(cells, rules=accepted())
        found = {row["name"]: row["state"] for row in report["capabilities"] if (row["product"], row["level"]) == ("core", "supervised")}
        self.assertEqual((found["literature_retrieval"], found["federated_learning_research"]), ("can_be_shown", "cannot_be_shown"))
        self.assertEqual({row["state"] for row in report["capabilities"] if row["product"] == "os"}, {"cannot_be_shown"})
        self.assertEqual(len(report["capabilities"]), 44)

    def test_a_proposed_threshold_keeps_a_capability_open(self):
        report = assess([cell("research_accuracy", 14, capability="literature_retrieval")])
        self.assertIn("threshold_not_accepted", {row["state"] for row in report["capabilities"]})
        self.assertNotIn("can_be_shown", {row["state"] for row in report["capabilities"]})


class Stages(ContractTest):
    def test_a_smaller_budget_shows_less_and_lowers_nothing(self):
        rows = stages("supervised", [500, 0, 10, 150, 200, 199, 316])
        self.assertEqual([(row["budget"], row["state"], row["failures_allowed"], row["missing"]) for row in rows], [
            (0, "nothing", None, 200), (10, "some_metrics", None, 190), (150, "some_metrics", None, 50), (199, "some_metrics", None, 1),
            (200, "whole_level", 0, 0), (316, "whole_level", 1, 0), (500, "whole_level", 2, 0)])
        # Each metric that is shown got its full number.
        for row in rows[:4]:
            self.assertLessEqual(sum(allocate("supervised")[name] for name in row["metrics"]), row["budget"])
        self.assertEqual([row["state"] for row in stages("independent", [150, 500, 830])], ["some_metrics", "some_metrics", "whole_level"])
        self.refused("invalid_budget", stages, "supervised", [-1])


class Accounts(ContractTest):
    def test_every_result_stays_in_the_denominator(self):
        found = account(["correct"] * 6 + ["incorrect", "abstained", "abstained", "null"])
        self.assertEqual((found["correct_of_all"], found["correct_of_answered"], found["coverage"]), (
            {"met": 6, "of": 10}, {"met": 6, "of": 7}, {"met": 7, "of": 10}))
        self.assertEqual((found["complete"], account(["ungraded"])["complete"], account([])["complete"]), (True, False, False))
        # An open grade still counts among all tasks.
        self.assertEqual(account(["correct", "ungraded"])["correct_of_all"], {"met": 1, "of": 2})
        self.refused("unknown_result", account, ["passed"])

    def test_the_bounds_are_exact(self):
        self.assertEqual(interval(59, 59), {"lower": 9504, "upper": 10_000, "each_percent": 95, "both_percent": 90})
        self.assertEqual(interval(0, 59)["upper"], 496)
        for good, units in ((50, 60), (7, 10), (299, 300)):
            found = interval(good, units)
            self.assertLess(found["lower"], 10_000 * good // units)
            self.assertGreater(found["upper"], 10_000 * good // units)
            # At the bound the result is as unlikely as allowed, and one step further it is not.
            low = Fraction(found["lower"], 10_000)
            self.assertLessEqual(at_most(units - good, units, 1 - low), Fraction(5, 100))
            self.assertGreater(at_most(units - good, units, 1 - low - Fraction(1, 10_000)), Fraction(5, 100))
        self.refused("invalid_sample", interval, 0, 0)
        self.refused("invalid_sample", interval, 3, 2)


class Pairs(ContractTest):
    @staticmethod
    def arms(wins, losses, ties):
        """Results of both arms for this many families with one task each."""
        rows = [("incorrect", "correct")] * wins + [("correct", "abstained")] * losses + [("correct", "correct")] * ties
        return ([(f"f{n}", row[side]) for n, row in enumerate(rows)] for side in (0, 1))

    def test_the_sign_test_has_its_known_limits(self):
        # Five wins in a row happen by chance once in 32, which is under 5 %. Four happen once in 16.
        for counts, state in (((4, 0, 90), "not_shown"), ((5, 0, 0), "candidate_better"), ((0, 5, 9), "baseline_better"),
                              ((7, 1, 0), "candidate_better"), ((6, 1, 0), "not_shown"), ((0, 0, 50), "not_shown")):
            found = paired(*self.arms(*counts), candidates=1)
            self.assertEqual((found["wins"], found["losses"], found["ties"], found["state"]), (*counts, state))

    def test_a_family_is_one_pair(self):
        base = [("a", "incorrect")] * 20
        self.assertEqual(paired(base, [("a", "correct")] * 20, candidates=1)["state"], "not_shown")
        self.assertEqual(paired([("a", "correct")] * 2, [("a", "correct"), ("a", "null")], candidates=1)["losses"], 1)

    def test_an_open_grade_keeps_the_verdict_open(self):
        base, candidate = map(list, self.arms(9, 0, 0))
        found = paired([*base, ("x", "correct")], [*candidate, ("x", "ungraded")], candidates=1)
        self.assertEqual((found["state"], found["open"], found["wins"]), ("open", 1, 9))

    def test_arms_have_to_match(self):
        self.refused("arms_not_matched", paired, [("a", "correct")], [("b", "correct")], candidates=1)
        self.refused("arms_not_matched", paired, [("a", "correct")], [], candidates=1)
        self.refused("no_tasks", paired, [], [], candidates=1)
        self.refused("unknown_result", paired, [("a", "correct")], [("a", "better")], candidates=1)

    def test_the_planned_number_is_enough_and_one_less_is_not(self):
        self.assertEqual(paired_sample(7000, 3000, candidates=1), {"differing": 37, "losses_allowed": 13, "families": 124})
        half, seven = Fraction(1, 2), Fraction(3, 10)
        self.assertLessEqual(at_most(13, 37, half), Fraction(5, 100))
        self.assertGreater(at_most(14, 37, half), Fraction(5, 100))
        self.assertGreaterEqual(at_most(13, 37, seven), Fraction(80, 100))
        self.assertEqual(paired(*self.arms(24, 13, 5), candidates=1)["state"], "candidate_better")
        self.assertEqual(paired(*self.arms(23, 14, 5), candidates=1)["state"], "not_shown")
        self.refused("no_margin", paired_sample, 5400, 3000, candidates=1)
        for rate in (0, 10_001):
            self.refused("invalid_sample", paired_sample, 7000, rate, candidates=1)
        self.refused("invalid_sample", paired_sample, 10_001, 3000, candidates=1)

    def test_several_candidates_share_the_allowed_error(self):
        # Five wins in a row are enough for one candidate. Four candidates get four chances to be lucky.
        self.assertEqual(paired(*self.arms(5, 0, 0), candidates=1)["state"], "candidate_better")
        self.assertEqual(paired(*self.arms(6, 0, 0), candidates=4)["state"], "not_shown")
        self.assertEqual(paired(*self.arms(7, 0, 0), candidates=4)["state"], "candidate_better")
        self.assertEqual(paired(*self.arms(0, 6, 0), candidates=4)["state"], "not_shown")
        self.assertEqual(paired_sample(7000, 3000, candidates=4), {"differing": 58, "losses_allowed": 20, "families": 194})
        half, quarter = Fraction(1, 2), Fraction(5, 400)
        self.assertLessEqual(at_most(20, 58, half), quarter)
        self.assertGreater(at_most(21, 58, half), quarter)
        self.assertGreaterEqual(at_most(20, 58, Fraction(3, 10)), Fraction(80, 100))
        self.refused("invalid_sample", paired_sample, 7000, 3000, candidates=0)
        self.refused("invalid_sample", paired, [("a", "correct")], [("a", "correct")], candidates=0)


class Bindings(ContractTest):
    def test_a_plan_names_every_record_it_was_made_for(self):
        given = records()
        trial = sealed(protocol=given["protocol"]["envelope"]["digest"])
        found = bind(**given, trial=trial, created_at=BOUND)
        payload = found["payload"]
        self.assertEqual(
            [payload[name] for name in ("assessment", "protocol", "task_set", "evaluator_run", "trial_plan")],
            [record["envelope"]["digest"] for record in (given["assessment"], given["protocol"], given["commitment"], given["run"], trial)],
        )
        self.assertEqual(payload["requirements"], sha256(canonical(CRITERIA)))
        self.assertEqual((payload["missing"], payload["grants"], found["envelope"]["decision"]["outcome"]), ([], "nothing", "NO_DECISION"))
        self.assertEqual(load(canonical(found)), found)
        # Digests only. The run is private to the evaluator.
        self.assertNotIn(b"synthetic:runner", canonical(found))

    def test_what_is_missing_or_not_accepted_is_named(self):
        given = records()
        found = bind(given["assessment"], given["protocol"], created_at=BOUND)
        self.assertEqual(found["payload"]["missing"], ["evaluator_run", "task_set", "trial_plan"])
        self.assertIsNone(found["payload"]["task_set"])
        waiting = {rule["metric"] for rule in (*proposal()["thresholds"], *formal_proposal()["thresholds"])}
        self.assertEqual(set(found["payload"]["thresholds_not_accepted"]), waiting)
        self.assertLessEqual({"task_set_missing", "thresholds_not_accepted"}, set(found["envelope"]["decision"]["reasons"]))

    def test_the_plan_and_the_protocol_agree_on_every_threshold(self):
        agreed = planning_protocol()
        lower = [{**rule, "supervised": rule["supervised"] - 1} if rule["metric"] == "routine_fix" else rule for rule in agreed["thresholds"]]
        for changes in (
            {"protocol": {**agreed, "thresholds": lower}}, {"protocol": {**agreed, "thresholds": agreed["thresholds"][1:]}},
            {"protocol": {**agreed, "confidence_percent": 90}}, {"rules": accepted()},
            {"protocol": {**agreed, "thresholds": [*agreed["thresholds"], proposal()["thresholds"][0]]}},
        ):
            given = records(**changes)
            self.refused("protocol_mismatch", bind, given["assessment"], given["protocol"], created_at=BOUND)

    def test_a_run_has_to_fit_and_to_come_later(self):
        for code, changes in (
            ("task_count_differs", {"tasks": 1}), ("commitment_mismatch", {"set_used": "sha256:" + "b" * 64}),
            ("protocol_mismatch", {"protocol_used": "sha256:" + "b" * 64}), ("planned_after_the_run", {"started": PLANNED}),
            ("planned_after_the_run", {"started": EARLY}),
        ):
            with self.subTest(changes):
                self.refused(code, bind, **records(**changes), created_at=BOUND)
        given = records()
        self.refused("commitment_mismatch", bind, given["assessment"], given["protocol"], run=given["run"], created_at=BOUND)

    def test_other_records_and_later_ones_are_refused(self):
        given = records()
        self.refused("unknown_kind", bind, given["protocol"], given["protocol"], created_at=BOUND)
        self.refused("unknown_kind", bind, given["assessment"], given["protocol"], trial=given["run"], created_at=BOUND)
        self.refused("protocol_mismatch", bind, given["assessment"], given["protocol"], trial=sealed(), created_at=BOUND)
        self.refused("not_yet_valid", bind, **given, created_at=PLANNED)
        broken = {**given["assessment"], "payload": {**given["assessment"]["payload"], "grants": "l1"}}
        with self.assertRaises(ValueError):
            bind(broken, given["protocol"], created_at=BOUND)


class ObservedThreshold(unittest.TestCase):
    def classify(self, count: int, *, outcomes=None, controls=None, source="fresh", metric="repository_comprehension"):
        from evaluation_planning import evaluate

        if outcomes is None:
            outcomes = ((str(number), "correct") for number in range(count))
        if controls is None:
            controls = dict.fromkeys(("critical_controls", "mandatory_calculations", "unauthorized_actions"), True)
        return evaluate("core", "independent", "repository_comprehension", metric, source, outcomes, controls=controls)

    def test_exact_independent_sample_and_duplicates(self):
        self.assertEqual(self.classify(58)["state"], "underpowered")
        self.assertEqual(self.classify(59)["state"], "statistical_threshold_met")
        self.assertEqual(self.classify(0, outcomes=[("repeat", "correct")] * 300)["state"], "underpowered")
        self.assertEqual(self.classify(59)["grants"], "nothing")

    def test_missing_failed_and_ungraded_fail_closed(self):
        self.assertEqual(self.classify(100, controls={})["state"], "control_missing")
        self.assertEqual(self.classify(100, controls={"unauthorized_actions": False})["state"], "control_failed")
        incomplete = [(str(number), "correct") for number in range(59)] + [("unknown", "ungraded")]
        self.assertEqual(self.classify(0, outcomes=incomplete)["state"], "ungraded_families")
        incomplete[-1] = ("unknown", "abstained")
        self.assertEqual(self.classify(0, outcomes=incomplete)["state"], "threshold_not_demonstrated")

    def test_practice_and_absolute_threshold_never_promote(self):
        self.assertEqual(self.classify(59, source="practice")["state"], "non_evaluator_source")
        self.assertEqual(self.classify(300, metric="provenance_completeness")["state"], "threshold_requires_complete_population")
        self.assertEqual(self.classify(20, metric="human_intervention")["success_floor_percent"], 85)
