"""What a planned evaluation could show (#172)."""

from planning_support import cell, plan
from support import ContractTest

from evaluation_planning import allocate, assess, collapse, formal_proposal, sizes, thresholds
from evaluation_planning.planner import FORMAL
from scorecard import proposal, supports


def accepted():
    """As if the owner had accepted every proposal. Only a test may say so."""
    return {name: {**rule, "status": "decided"} for name, rule in thresholds().items()}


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
            self.assertEqual({row["fresh_families"] for row in report["capabilities"]}, {0})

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
