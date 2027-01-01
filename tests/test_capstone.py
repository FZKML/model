"""Regression tests for the synthetic single-checkpoint capstone."""

import sys
import tempfile
import unittest
from pathlib import Path

from fzkml_common import canonical, load, verify

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks"))

from benchmarks.protocol.capstone.fixtures import Case, roster
from benchmarks.protocol.capstone.replay import readiness, run_case, run_suite


class CapstoneTests(unittest.TestCase):
    def test_published_rosters_and_open_dependencies(self):
        matrix = readiness()
        rows = {row["issue"]: row["status"] for row in matrix["dependencies"]}
        self.assertEqual(len([case for case in roster() if case.expected == "bundle_ready"]), 12)
        self.assertEqual(len([case for case in roster() if case.expected != "bundle_ready"]), 25)
        self.assertEqual(len(roster(drafts=True)), 44)
        self.assertEqual(rows[256], "merged")
        self.assertEqual(rows[258], "review_domains_pending")
        self.assertTrue(all(rows[issue] == "draft" for issue in (259, 260, 261)))
        self.assertEqual(rows[268], "approval_required")
        self.assertEqual(matrix["independent_acceptance"], "NOT_OBTAINED")

    def test_receipts_link_exact_sources_mock_test_artifacts_and_one_plan(self):
        case = Case("round-00", 0)
        with tempfile.TemporaryDirectory() as directory:
            saved = Path(directory)
            report = run_case(case, save=saved)
            self.assertEqual(report, load((saved / "round-00.json").read_bytes()))
            linked = [load((saved / f"{ref['digest'][7:]}.json").read_bytes()) for ref in report["envelope"]["inputs"]]
        data = report["payload"]
        self.assertEqual(data["observed"], "bundle_ready")
        self.assertEqual(data["authority"], "NONE")
        self.assertEqual(data["release"], "WITHHELD")
        self.assertEqual(data["mock_calls"], 1)
        self.assertEqual(data["numeric"]["weighted_sum"], -11)
        self.assertEqual(data["numeric"]["exact"], {"numerator": -11, "denominator": 4})
        self.assertEqual(len({citation["repository"] for citation in data["citations"]}), 2)
        self.assertEqual(data["arms"]["deterministic"]["shared_gates"], data["arms"]["mock"]["shared_gates"])
        self.assertEqual(data["arms"]["deterministic"]["model_calls"], 0)
        self.assertEqual(data["arms"]["mock"]["model_calls"], 1)
        self.assertEqual(data["proposed_patch"]["boundary"], "mock_worker")
        self.assertEqual(data["independent_acceptance"], "NOT_OBTAINED")

        kinds = [rec["envelope"]["kind"] for rec in linked]
        self.assertEqual(kinds.count("routing.unified_plan"), 1)
        self.assertEqual(kinds.count("routing.unified_trace"), 2)
        self.assertEqual(kinds.count("repair.evidence"), 2)
        self.assertEqual(kinds.count("worker.run"), 2)
        self.assertIn("observer.assessment", kinds)
        traces = [record["payload"] for record in linked if record["envelope"]["kind"] == "routing.unified_trace"]
        self.assertTrue(all(trace["plan"] == data["plan"] for trace in traces))
        results = [record["payload"] for record in linked if record["envelope"]["kind"] == "inference.receipt"]
        self.assertEqual([result["build_digest"] for result in results], [data["model"]["build"]])

    def test_deterministic_only_uses_the_same_patch_with_no_provider_call(self):
        positive = Case("round-01", 1)
        matched = run_case(positive)["payload"]
        no_model = run_case(positive, include_mock=False)["payload"]
        self.assertEqual(no_model["observed"], "bundle_ready")
        self.assertEqual(no_model["plan"], matched["plan"])
        self.assertEqual(no_model["numeric"], matched["numeric"])
        self.assertEqual(no_model["proposed_patch"]["diff"], matched["proposed_patch"]["diff"])
        self.assertEqual(no_model["mock_calls"], 0)
        self.assertEqual(set(no_model["arms"]), {"deterministic"})

    def test_smoke_refuses_stale_pin_outside_write_and_interruption(self):
        result = run_suite(smoke=True)
        self.assertEqual(result["disagreements"], 0)
        self.assertEqual(result["release_count"], 0)
        self.assertEqual(result["bundle_ready"], 1)
        negatives = {row["case"]: row["observed"] for row in result["cases"] if row["expected"] != "bundle_ready"}
        self.assertEqual(negatives, {
            "stale_pin": "source_incomplete", "patch_outside_scope": "path_escape", "interrupted_patch": "interrupted",
        })

    def test_revocation_and_unsupported_claim_withhold_citations_before_mock(self):
        for fault in ("revoked_after_retrieval", "unsupported_source_claim"):
            case = next(case for case in roster() if case.fault == fault)
            with self.subTest(fault=fault):
                report = run_case(case)
                self.assertEqual(verify(report)["payload"]["observed"], case.expected)
                self.assertEqual(report["payload"]["citations"], [])
                self.assertEqual(report["payload"]["mock_calls"], 0)
                self.assertIsNone(report["payload"]["proposed_patch"])
                self.assertNotIn(b"PRIVATE_REPLAY_CANARY", canonical(report))
