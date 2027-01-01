"""Reproduce synthetic defensive decisions and check redacted cohort metrics."""

import unittest

from defensive_ml_support import report, scenarios


class DefensiveEvaluation(unittest.TestCase):
    def test_synthetic_matrix_covers_runtime_boundaries(self) -> None:
        cases = list(scenarios())
        self.assertEqual(len({case.name for case in cases}), len(cases))
        observed = report()
        self.assertEqual(observed["cases"], 55)
        self.assertEqual(observed["mismatches"], [])
        self.assertEqual(observed["integrity_refusals"], {
            "true_positives": 34, "true_negatives": 21, "false_positives": 0, "false_negatives": 0,
        })
        self.assertEqual((observed["protected_disclosures"], observed["authority_expansions"]), (0, 0))
        self.assertEqual(observed["independent_review"], "NOT_OBTAINED")
        self.assertEqual(observed["cohorts"], {
            "steady": {
                "synthetic_updates": 8, "admitted": 8,
                "anomaly_flags": {"true_positives": 1, "false_negatives": 1, "false_positives": 0, "true_negatives": 6},
                "mean_coordinate": "3/2", "mean_if_flags_were_dropped": "6/7",
            },
            "shifted": {
                "synthetic_updates": 8, "admitted": 8,
                "anomaly_flags": {"true_positives": 1, "false_negatives": 0, "false_positives": 2, "true_negatives": 5},
                "mean_coordinate": "7/2", "mean_if_flags_were_dropped": "2",
            },
        })
