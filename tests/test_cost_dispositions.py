"""Detailed dispositions account for every spent or missing cost without granting acceptance."""

from fzkml_common import canonical, load
from metrics_support import MISSING, SECRET, MetricsWorld, attempt, measured
from observability import run_key
from observability.collect import ATTEMPT
from support import NOW, ContractTest


class DispositionTest(ContractTest):
    def setUp(self):
        self.world = MetricsWorld()
        self.addCleanup(self.world.close)

    def emit(self, task, state, disposition, cost):
        key = run_key(SECRET, task)
        self.world.plan(key, 1)
        row = attempt(run=key, state=state, cost=cost)
        return self.world.metrics.receive(ATTEMPT, row | {"disposition": disposition}, NOW)

    def test_terminal_costs_and_independent_denominator(self):
        for label, state, charge in (
            ("refused", "FAILED", 2), ("expired", "TIMED_OUT", 3), ("failed", "FAILED", 5),
            ("cancelled", "CANCELLED", 7), ("late", "TIMED_OUT", 11), ("successful", "COMPLETED", 13),
        ):
            self.assertTrue(self.emit(label, state, label, measured(charge)))
            self.assertFalse(self.emit(label, state, label, measured(charge)))
        self.world.attempt("old", state="TIMED_OUT", cost=measured(17))
        self.world.review("successful")
        self.world.review("late", decision="e")
        report = load(canonical(self.world.summary()))["payload"]
        self.assertEqual(report["schema_version"], "1.2.0")
        self.assertEqual(report["counts"]["accepted"], 1)
        self.assertEqual(report["dispositions"]["unknown"]["known_cost_microunits"], 17)
        self.assertEqual(report["dispositions"]["late"], {"attempts": 1, "known_cost_microunits": 11, "missing_costs": 0})
        self.assertEqual(report["cost"]["attempts_microunits"], 58)
        self.assertEqual(report["cost"]["per_accepted_microunits"], 138)
        self.assertEqual(report["cohort"], self.world.summary()["payload"]["cohort"])

    def test_missing_and_contradictory_evidence(self):
        self.refused("contradictory_disposition", self.emit, "bad", "COMPLETED", "late", measured(10))
        self.emit("late", "TIMED_OUT", "late", MISSING)
        payload = self.world.summary()["payload"]
        self.assertEqual(payload["dispositions"]["late"]["missing_costs"], 1)
        self.assertIsNone(payload["cost"]["per_accepted_microunits"])
        self.assertNotIn('"bad"', canonical(payload).decode())
