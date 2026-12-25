import json
import sys
import unittest
from dataclasses import replace
from unittest import mock

from support import ACTOR, NOW, ContractTest

from experiments import problems, seal_card, synthetic
from experiments.synthetic import EXPECTED, SCENARIOS, SEEDS, card, execute, registration, runs, summary
from fzkml_common import seal, validate, verify

FINDINGS = {
    "federation-scarce": "supported", "federation-noiseless": "supported", "federation-plentiful": "not_shown",
    "federation-shifted": "worse", "federation-one-site-differs": "not_shown", "federation-some-runs-abort": "incomplete",
    "federation-most-runs-abort": "not_estimable", "precision-fine": "supported", "precision-coarse": "worse",
    "verification-with-faults": "supported", "verification-work": "worse",
}


class SyntheticTest(ContractTest):
    def test_expected_outcomes(self) -> None:
        found = {name: summary(name) for name in SCENARIOS}
        self.assertEqual(found, json.loads(EXPECTED.read_text()))
        self.assertEqual({name: item["finding"] for name, item in found.items()}, FINDINGS)

    def test_records_are_sound(self) -> None:
        for name in SCENARIOS:
            item = registration(name)
            self.assertEqual(problems(item), [], name)
            for run in runs(name, item)[:2]:
                validate(run, "experiment/run-1.0.0.json")

    def test_only_the_factor_differs(self) -> None:
        for name, scenario in SCENARIOS.items():
            one, two = (execute(scenario, arm, 3) for arm in (scenario.baseline, scenario.treatment))
            self.assertEqual(one["data"], two["data"], name)
            arms = [{s["name"]: s["value"] for s in arm["settings"]} for arm in registration(name)["arms"]]
            self.assertEqual([key for key in arms[0] if arms[0][key] != arms[1][key]], [scenario.factor])

    def test_failed_runs_keep_their_counts(self) -> None:
        name = "federation-most-runs-abort"
        item = registration(name)
        failed = [run for run in runs(name, item) if run["status"] == "failed"]
        self.assertEqual(len(failed), 19)
        self.assertEqual({(run["failure"], len(run["results"])) for run in failed}, {("client_missing", 0)})
        self.assertGreater(sum(run["cost"]["bytes"] for run in failed), 0)
        self.assertTrue(any(run["attempt"] == 2 for run in failed))

    def test_dropout_and_faults_reach_the_counts(self) -> None:
        scarce = [execute(SCENARIOS["federation-scarce"], "mean", seed)["clients"] for seed in SEEDS]
        self.assertLess(sum(c["completed"] for c in scarce), sum(c["invited"] for c in scarce))
        faults = SCENARIOS["verification-with-faults"]
        for seed in SEEDS:
            open_, checked = (execute(faults, arm, seed)["clients"] for arm in ("none", "recompute"))
            self.assertEqual(open_["accepted"], open_["completed"])
            self.assertLessEqual(checked["accepted"], open_["accepted"])
        # Without faults a check changes the work and nothing else.
        one, two = (execute(SCENARIOS["verification-work"], arm, 1) for arm in ("none", "recompute"))
        self.assertEqual((one["slopes"], one["clients"]), (two["slopes"], two["clients"]))
        self.assertEqual((one["work"], two["work"]), ((24, 0), (24, 24)))

    def test_everybody_missing_keeps_the_last_slope(self) -> None:
        nobody = replace(SCENARIOS["federation-scarce"], dropout=(1, 1))
        done = execute(nobody, "mean", 1)
        self.assertEqual((done["clients"]["completed"], done["bytes"], set(done["slopes"].values())), (0, 0, {0}))

    def test_descent_reaches_the_known_slope(self) -> None:
        exact = replace(SCENARIOS["federation-plentiful"], noise=0)
        with mock.patch.object(synthetic, "ROUNDS", 60):
            for arm in ("local", "mean"):
                for slope in execute(exact, arm, 1)["slopes"].values():
                    self.assertLessEqual(abs(slope - synthetic.ONE), 8, arm)

    def test_sealed_card_decides_nothing(self) -> None:
        def record(kind: str, payload: dict) -> dict:
            return seal(kind=f"experiment.{kind}", subject_id="synthetic:experiment", payload=payload,
                        purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW)

        item = registration("precision-coarse")
        done = [record("run", run) for run in runs("precision-coarse", item)]
        sealed = verify(seal_card(record("registration", item), done, actor=ACTOR, created_at="2030-01-10T00:00:00Z"))
        self.assertEqual(sealed["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(sealed["payload"], card("precision-coarse"))
        self.assertEqual(sealed["payload"]["learning_validity_review"], "NOT_OBTAINED")

    def test_a_changed_outcome_is_refused(self) -> None:
        with mock.patch.object(sys, "argv", ["synthetic", "--check"]), mock.patch.object(
            synthetic, "summary", return_value={}
        ):
            self.refused("expected_outcome_differs", synthetic.main)


if __name__ == "__main__":
    unittest.main()
