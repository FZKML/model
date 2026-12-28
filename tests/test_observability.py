"""Metrics, summaries and budgets (#40)."""

import sqlite3
import unittest
from typing import Any
from unittest import mock

from fzkml_common import Ledger
from metrics_support import MISSING, SECRET, MetricsWorld, attempt, estimated, measured, review, serving
from observability import Budget, Metrics, run_key
from observability.collect import ATTEMPT, CONFLICT, REVIEW
from support import NOW, ContractTest, digest


class MetricsTest(ContractTest):
    def setUp(self) -> None:
        self.world = MetricsWorld()
        self.addCleanup(self.world.close)

    def totals(self, **options: Any) -> dict[str, Any]:
        payload: dict[str, Any] = self.world.summary(**options)["payload"]
        return payload


class CollectTest(MetricsTest):
    def test_a_replayed_report_counts_once(self) -> None:
        self.assertEqual([self.world.attempt(), self.world.attempt()], [True, False])
        self.assertEqual(self.totals()["cost"]["attempts_microunits"], 100)

    def test_a_replay_after_a_new_epoch_counts_once(self) -> None:
        self.world.attempt()
        self.world.ledger.advance_epoch("rotation")
        self.assertFalse(self.world.attempt())

    def test_a_different_report_is_a_conflict_and_neither_is_used(self) -> None:
        self.world.attempt()
        for _ in range(2):
            self.refused("conflicting_event", self.world.attempt, cost=measured(1))
        self.assertEqual(self.world.ledger.count(CONFLICT), 1)
        found = self.totals()
        self.assertEqual((found["status"], found["counts"]["conflicts"], found["cost"]["attempts_microunits"]), ("COST_INCOMPLETE", 1, 0))
        self.assertIn("conflicting_reports", found["alerts"])

    def test_an_outage_never_reaches_the_work(self) -> None:
        def work(metrics: Metrics) -> str:
            metrics.emit(ATTEMPT, attempt(), NOW)
            return "original outcome"
        ledger = Ledger()
        metrics = Metrics(ledger)
        ledger.close()
        self.assertEqual((work(metrics), metrics.dropped), ("original outcome", 1))
        for payload in ({}, {**attempt(), "prompt": "x"}, {**attempt(), "stages": 5}):
            self.assertFalse(self.world.metrics.emit(ATTEMPT, payload, NOW))

    def test_a_malformed_report_is_refused_by_contract(self) -> None:
        self.world.attempt()
        without = {key: value for key, value in attempt().items() if key != "run"}
        for payload in ({}, without, {**attempt(), "stages": 5}, {**attempt(), "usage": [1]}, [], None):
            self.refused("schema_violation", self.world.metrics.receive, ATTEMPT, payload, NOW)
        self.refused("schema_violation", self.world.metrics.receive, REVIEW, {**review(), "seconds": 3}, NOW)
        self.assertEqual(self.world.ledger.history(CONFLICT), [])

    def test_a_missing_value_is_not_zero(self) -> None:
        for cell in ({"value": None, "basis": "measured"}, {"value": 0, "basis": "missing"}):
            self.refused("contradictory_cell", self.world.attempt, cost=cell)

    def test_no_field_can_hold_content(self) -> None:
        for extra in ("prompt", "task", "path", "repository", "error", "model_input"):
            payload = {**attempt(), extra: "synthetic"}
            self.refused("unknown_field", self.world.metrics.receive, ATTEMPT, payload, NOW)
        self.refused("schema_violation", self.world.attempt, task_class="fix the login page")
        self.refused("schema_violation", self.world.attempt, run="agent/one")

    def test_run_keys(self) -> None:
        self.assertEqual(run_key(SECRET, "one"), run_key(SECRET, "one"))
        self.assertNotEqual(run_key(SECRET, "one"), run_key(b"other".ljust(32, b"-"), "one"))
        self.assertNotIn("one", run_key(SECRET, "one"))
        self.refused("weak_key", run_key, b"short", "one")


class SummaryTest(MetricsTest):
    def test_failed_attempts_and_reviews_are_part_of_the_price(self) -> None:
        world = self.world
        world.attempt("one", 1, state="FAILED")
        world.attempt("one", 2)
        world.attempt("two", 1, state="TIMED_OUT")
        world.attempt("three", 1, state="CANCELLED", cost=measured(1))
        world.review("one")
        world.review("two", "b", decision=None)
        found = self.totals()
        self.assertEqual(found["status"], "COMPLETE")
        self.assertEqual(found["cost"], {
            "attempts_microunits": 301, "reviews_microunits": 80, "basis": "measured", "per_accepted_microunits": 381,
        })
        self.assertEqual((found["counts"]["retries"], found["counts"]["accepted"], found["review_seconds"]), (1, 1, 120))
        self.assertEqual(found["alerts"], ["attempts_timed_out"])

    def test_price_is_rounded_up(self) -> None:
        for task, decision in (("one", "d"), ("two", "e")):
            self.world.attempt(task)
            self.world.review(task, decision=decision)
        self.world.attempt("three", cost=measured(1))
        self.assertEqual(self.totals()["cost"]["per_accepted_microunits"], 141)

    def test_nothing_accepted_is_not_free(self) -> None:
        self.world.attempt()
        found = self.totals()
        self.assertEqual((found["status"], found["cost"]["per_accepted_microunits"], found["cost"]["attempts_microunits"]), ("NO_ACCEPTED_RESULTS", None, 100))
        self.world.review(decision="f")
        self.assertEqual(self.totals()["status"], "NO_ACCEPTED_RESULTS")

    def test_an_empty_cohort(self) -> None:
        found = self.totals()
        self.assertEqual((found["status"], found["cost"]["per_accepted_microunits"], found["alerts"]), ("EMPTY_COHORT", None, []))
        self.assertIsNone(found["stages"]["queue"])

    def test_a_lost_report_leaves_the_cost_unknown(self) -> None:
        self.world.attempt()
        self.world.review()
        self.world.plan(run_key(SECRET, "two"), 1)
        found = self.totals()
        self.assertEqual((found["status"], found["counts"]["missing_attempts"], found["cost"]["per_accepted_microunits"]), ("COST_INCOMPLETE", 1, None))
        self.assertIn("reports_missing", found["alerts"])

    def test_a_missing_cost_and_an_estimate(self) -> None:
        self.world.attempt(cost=estimated(100))
        self.world.review()
        self.assertEqual((self.totals()["status"], self.totals()["cost"]["basis"]), ("COMPLETE", "estimated"))
        self.world.attempt("two", cost=MISSING)
        found = self.totals()
        self.assertEqual((found["status"], found["missing"]["cost_microunits"]), ("COST_INCOMPLETE", 1))

    def test_a_missing_review_cost(self) -> None:
        self.world.attempt()
        self.world.review(cost_microunits=MISSING)
        self.assertEqual(self.totals()["status"], "COST_INCOMPLETE")

    def test_only_a_confirmed_decision_about_finished_work_counts(self) -> None:
        self.world.attempt("one", state="FAILED")
        self.world.review("one")
        self.assertEqual(self.totals()["counts"]["accepted"], 0)
        self.world.attempt("two")
        self.world.review("two", decision="e")
        self.assertEqual(self.totals()["counts"]["accepted"], 1)
        self.assertEqual(self.totals(confirm=lambda *_: "yes")["counts"]["accepted"], 0)

    def test_acceptance_is_counted_once(self) -> None:
        for task in ("one", "two"):
            self.world.attempt(task)
            self.world.review(task)
        self.assertEqual(self.totals()["counts"]["accepted"], 1)
        self.world.review("one", "b", decision="e")
        # "d" fits both runs and "e" only the first, in whichever order the runs are looked at.
        self.assertEqual(self.totals()["counts"]["accepted"], 2)

    def test_a_lost_review_leaves_the_cost_unknown(self) -> None:
        self.world.attempt()
        self.world.review()
        lost = review(mark="b", cost_microunits=measured(1000000))
        self.world.due.append((lost["run"], lost["review"]))
        found = self.totals()
        self.assertEqual((found["status"], found["counts"]["missing_reviews"]), ("COST_INCOMPLETE", 1))
        self.assertIsNone(found["cost"]["per_accepted_microunits"])
        self.assertIn("reports_missing", found["alerts"])

    def test_a_report_dropped_in_an_outage_leaves_the_cost_unknown(self) -> None:
        self.world.attempt()
        self.world.review()
        self.assertEqual(self.totals()["status"], "COMPLETE")
        with mock.patch.object(self.world.ledger, "append", side_effect=sqlite3.OperationalError):
            self.assertFalse(self.world.metrics.emit(REVIEW, review(mark="b"), NOW))
        found = self.totals()
        self.assertEqual((found["status"], found["counts"]["lost_reports"]), ("COST_INCOMPLETE", 1))
        self.assertIsNone(found["cost"]["per_accepted_microunits"])
        self.assertIn("reports_missing", found["alerts"])

    def test_a_disputed_review_leaves_the_cost_unknown(self) -> None:
        self.world.attempt()
        self.world.review()
        changed = review(cost_microunits=measured(1))
        self.refused("conflicting_event", self.world.metrics.receive, REVIEW, changed, NOW)
        found = self.totals()
        self.assertEqual((found["status"], found["counts"]["conflicts"], found["counts"]["reviews"]), ("COST_INCOMPLETE", 1, 0))

    def test_reports_about_other_work_change_nothing(self) -> None:
        self.world.attempt()
        self.world.review()
        before = self.totals()
        for kind, payload in ((ATTEMPT, attempt("elsewhere")), (REVIEW, review("elsewhere", "c"))):
            self.world.metrics.receive(kind, payload, NOW)
        self.assertEqual(self.totals(), before)

    def test_impossible_plans_and_limits(self) -> None:
        self.world.plan(run_key(SECRET, "one"), 0)
        self.refused("schema_violation", self.totals)
        self.refused("schema_violation", Budget, self.world.ledger, "week", -1)

    def test_a_report_nobody_planned_leaves_the_cost_unknown(self) -> None:
        self.world.attempt()
        self.world.review()
        self.assertEqual(self.totals()["status"], "COMPLETE")
        for kind, payload in ((ATTEMPT, attempt(number=2)), (REVIEW, review(mark="c"))):
            self.world.metrics.receive(kind, payload, NOW)
        found = self.totals()
        self.assertEqual((found["status"], found["counts"]["unplanned_reports"]), ("COST_INCOMPLETE", 2))
        self.assertIn("unplanned_reports", found["alerts"])

    def test_the_verifier_is_asked_about_run_and_decision(self) -> None:
        self.world.attempt()
        self.world.review()
        asked: list[tuple[str, str]] = []
        self.totals(confirm=lambda *args: bool(asked.append(args)))
        self.assertEqual(asked, [(run_key(SECRET, "one"), digest("d"))])

    def test_median_and_p95(self) -> None:
        for number in range(1, 21):
            self.world.attempt(str(number), stages={"queue": measured(number)})
        self.world.attempt("late", stages={"queue": MISSING})
        found = self.totals()
        self.assertEqual(found["stages"]["queue"], {"count": 20, "median": 10, "p95": 19})
        self.assertEqual(found["missing"]["queue"], 1)

    def test_one_task_class_at_a_time(self) -> None:
        self.world.attempt()
        self.world.attempt("two", task_class="proof")
        self.refused("mixed_cohort", self.world.summary, task_class="patch")

    def test_a_new_summary_replaces_the_old_one_openly(self) -> None:
        self.world.attempt()
        self.assertEqual(self.world.summary()["envelope"]["revision"], 1)
        self.world.review()
        self.assertEqual(self.world.summary()["envelope"]["revision"], 2)


class ServingTest(MetricsTest):
    def served(self, **options: Any) -> dict[str, Any]:
        found: dict[str, Any] = self.totals(**options)["serving"]
        return found

    def test_old_reports_stay_as_they_were(self) -> None:
        self.world.attempt()
        record = self.world.summary()
        self.assertNotIn("serving", record["payload"])
        self.assertEqual(record["payload"]["schema_version"], "1.0.0")
        self.world.attempt("two", serving=serving())
        self.assertFalse(self.world.attempt("two", serving=serving()))
        self.assertEqual(self.world.summary()["payload"]["schema_version"], "1.1.0")
        self.refused("conflicting_event", self.world.attempt, serving=serving())

    def test_what_serving_took_failed_attempts_included(self) -> None:
        self.world.attempt("one", 1, state="FAILED", serving=serving("cold", accelerator_memory_bytes=measured(900)), stages={"inference": measured(2000)})
        self.world.attempt("one", 2, serving=serving(), stages={"inference": measured(300)})
        self.world.attempt("two", 1, state="TIMED_OUT", serving=serving(generation_milliseconds=measured(3000)), stages={"inference": measured(500)})
        self.world.review("one")
        self.assertEqual(self.served(configuration=digest("a")), {
            "configuration": digest("a"), "starts": {"cold": 1, "warm": 2, "unknown": 0},
            "latency": {"cold": {"count": 1, "median": 2000, "p95": 2000}, "warm": {"count": 2, "median": 300, "p95": 500}},
            "load": {"count": 1, "median": 900, "p95": 900},
            "peak_memory_bytes": 10, "peak_accelerator_memory_bytes": 900,
            "tokens": {"input": 30, "output": 30, "basis": "measured", "per_accepted": 60},
            "throughput": {"count": 3, "output_tokens_per_1000_seconds": 6000}, "accepted_basis_points": 5000,
            "missing": {"accelerator_memory_bytes": 0, "load_milliseconds": 0, "generation_milliseconds": 0, "serving": 0},
        })

    def test_unknown_is_null_and_counted(self) -> None:
        cells = {name: MISSING for name in ("accelerator_memory_bytes", "load_milliseconds", "generation_milliseconds")}
        usage = {**attempt()["usage"], "output_tokens": MISSING, "peak_memory_bytes": MISSING}
        self.world.attempt(serving=serving("unknown", None, **cells), usage=usage)
        self.world.review()
        found = self.served()
        for name in ("configuration", "load", "peak_memory_bytes", "peak_accelerator_memory_bytes", "throughput"):
            self.assertIsNone(found[name], name)
        self.assertEqual((found["latency"], found["tokens"]["per_accepted"], found["tokens"]["basis"]), ({"cold": None, "warm": None}, None, "missing"))
        self.assertEqual(set(found["missing"].values()), {0, 1})
        self.assertEqual(found["accepted_basis_points"], 10000)

    def test_a_rate_uses_tokens_and_time_of_the_same_attempts(self) -> None:
        self.world.attempt("one", serving=serving())
        self.world.attempt("two", serving=serving(generation_milliseconds=MISSING), usage={**attempt()["usage"], "output_tokens": measured(10**6)})
        self.world.attempt("three", serving=serving(generation_milliseconds=measured(0)))
        self.assertEqual(self.served()["throughput"], {"count": 1, "output_tokens_per_1000_seconds": 10000})

    def test_no_rates_from_an_incomplete_cohort(self) -> None:
        self.world.attempt(serving=serving())
        self.world.review()
        self.assertEqual((self.served()["accepted_basis_points"], self.served()["tokens"]["per_accepted"]), (10000, 20))
        self.world.plan(run_key(SECRET, "two"), 1)
        self.assertEqual((self.served()["accepted_basis_points"], self.served()["tokens"]["per_accepted"]), (None, None))

    def test_nothing_accepted_has_no_token_price(self) -> None:
        self.world.attempt(serving=serving())
        self.assertEqual((self.served()["accepted_basis_points"], self.served()["tokens"]["per_accepted"]), (0, None))

    def test_one_model_arm_at_a_time(self) -> None:
        self.world.attempt("one", serving=serving())
        self.world.attempt("two", serving=serving(mark="b"))
        self.assertIsNone(self.served()["configuration"])
        self.refused("mixed_cohort", self.world.summary, configuration=digest("a"))
        # An attempt that names no arm is not taken for this one.
        self.world.attempt("two", 2)
        self.assertEqual(self.served()["missing"]["serving"], 1)
        self.world.planned.remove((run_key(SECRET, "two"), 1))
        self.assertIsNone(self.served()["configuration"])
        self.refused("mixed_cohort", self.world.summary, configuration=digest("a"))

    def test_contradictions_are_refused(self) -> None:
        self.refused("contradictory_cell", self.world.attempt, serving=serving(load_milliseconds=measured(5)))
        self.refused("contradictory_cell", self.world.attempt, serving=serving(accelerator_memory_bytes={"value": 0, "basis": "missing"}))
        self.refused("unknown_field", self.world.attempt, serving={**serving(), "model": "x"})
        self.refused("schema_violation", self.world.attempt, serving=serving(start="lukewarm"))
        self.refused("schema_violation", self.world.attempt, serving=None)
        self.refused("unknown_field", self.world.metrics.receive, REVIEW, {**review(), "serving": serving()}, NOW)


class BudgetTest(MetricsTest):
    def setUp(self) -> None:
        super().setUp()
        self.budget = Budget(self.world.ledger, "weekly", 100)
        self.one, self.two = run_key(SECRET, "one"), run_key(SECRET, "two")

    def test_new_work_stops_before_the_limit_is_passed(self) -> None:
        self.budget.admit(self.one, 1, 60, NOW)
        self.refused("budget_overrun", self.budget.admit, self.two, 1, 41, NOW)
        self.budget.admit(self.two, 1, 40, NOW)
        self.refused("budget_overrun", self.budget.admit, self.two, 2, 0, NOW)

    def test_an_overrun_stops_everything_new(self) -> None:
        self.budget.admit(self.one, 1, 10, NOW)
        self.budget.settle(self.one, 1, 500, NOW)
        self.assertEqual(self.budget.charged(), 500)
        self.refused("budget_overrun", self.budget.admit, self.two, 1, 0, NOW)

    def test_unknown_cost_frees_nothing(self) -> None:
        self.budget.admit(self.one, 1, 60, NOW)
        self.budget.settle(self.one, 1, None, NOW)
        self.assertEqual(self.budget.charged(), 60)

    def test_known_cost_frees_the_rest_once(self) -> None:
        self.budget.admit(self.one, 1, 60, NOW)
        self.budget.settle(self.one, 1, 20, NOW)
        self.assertEqual(self.budget.charged(), 20)
        self.refused("already_settled", self.budget.settle, self.one, 1, 0, NOW)
        self.refused("already_reserved", self.budget.admit, self.one, 1, 1, NOW)
        self.refused("unknown_reservation", self.budget.settle, self.two, 1, 0, NOW)

    def test_budgets_are_separate(self) -> None:
        self.budget.admit(self.one, 1, 100, NOW)
        Budget(self.world.ledger, "other", 100).admit(self.one, 1, 100, NOW)

    def test_two_holders_of_one_budget_see_each_other(self) -> None:
        other = Budget(self.world.ledger, "weekly", 100)
        self.budget.admit(self.one, 1, 60, NOW)
        self.assertEqual((other.charged(), self.budget.charged()), (60, 60))
        other.settle(self.one, 1, 30, NOW)
        self.assertEqual((other.charged(), self.budget.charged()), (30, 30))
        other.admit(self.two, 1, 60, NOW)
        self.refused("budget_overrun", self.budget.admit, self.one, 2, 20, NOW)

    def test_what_was_rolled_back_is_not_remembered(self) -> None:
        ledger = self.world.ledger
        self.budget.admit(self.one, 1, 10, NOW)
        with self.assertRaises(ZeroDivisionError), ledger.transaction():
            self.budget.admit(self.two, 1, 50, NOW)
            self.budget.admit(self.two, 2, 40, NOW)
            self.assertEqual(self.budget.charged(), 100)
            self.refused("budget_overrun", self.budget.admit, self.two, 3, 0, NOW)
            raise ZeroDivisionError
        self.assertEqual(self.budget.charged(), 10)
        # The next record gets a number that was used before, and must still be seen.
        Budget(ledger, "weekly", 100).admit(self.two, 1, 90, NOW)
        self.assertEqual(self.budget.charged(), 100)

    def test_a_record_is_read_once(self) -> None:
        """A thousand attempts must not cost a million reads."""
        with mock.patch.object(self.world.ledger, "reader", wraps=self.world.ledger.reader) as reader:
            for number in range(1, 11):
                self.budget.admit(self.one, number, 1, NOW)
            self.budget.charged()
            self.assertEqual(reader.load.call_count, 10)

    def test_a_budget_that_cannot_be_read_admits_nothing(self) -> None:
        ledger = Ledger()
        budget = Budget(ledger, "weekly", 100)
        ledger.close()
        with self.assertRaises(sqlite3.Error):
            budget.admit(self.one, 1, 1, NOW)


if __name__ == "__main__":
    unittest.main()
