"""The operational plan reads producer evidence without granting authority."""

import sys
import unittest
from pathlib import Path

from fzkml_common import ContractError, canonical, loads
from programme_status import build
from programme_support import Programme, plan

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docs" / "programme"))

from operational import dependency_order, view


class OperationalViewTests(unittest.TestCase):
    def setUp(self):
        world = Programme(issues=268)
        self.addCleanup(world.close)
        written = plan(issues=range(1, 269), decisions=[(i, "open") for i in range(1, 12)])
        self.base = world.history.head()
        self.report = canonical(build(world.snapshot(written), written))
        self.graph = (ROOT / "docs/programme/operational.json").read_bytes()
        self.criteria = (ROOT / "src/readiness/criteria.json").read_bytes()

    def test_graph_uses_live_criteria_and_keeps_study_separate_from_serving(self):
        result = view(self.report, self.graph, self.criteria, base=self.base)
        stages = {row["id"]: row for row in result["stages"]}
        self.assertIn("restricted_pilot", stages["qualified_serving"]["needs"])
        self.assertNotIn("specialization_study", stages["qualified_serving"]["needs"])
        self.assertTrue(all(row["authorization"] == "NOT_VERIFIED" for row in stages.values()))
        self.assertEqual(result["operational_authority"], "NONE")
        self.assertEqual(result["independent_acceptance"], "NOT_OBTAINED")
        criteria = loads(self.criteria)
        self.assertEqual([row["requirements"] for row in result["milestones"]],
                         [row["requirements"] for row in criteria["levels"]])
        self.assertEqual(result["milestones"][0]["criteria_blockers"], ["authoritative_register_unresolved"])
        self.assertEqual(canonical(result), canonical(view(self.report, self.graph, self.criteria, base=self.base)))

    def test_stale_report_and_missing_evidence_are_refused(self):
        with self.assertRaisesRegex(ContractError, "stale_programme_report"):
            view(self.report, self.graph, self.criteria, base="a" * 40)
        graph = loads(self.graph)
        graph["stages"][0]["issues"] = [269]
        with self.assertRaisesRegex(ContractError, "operational_input_missing"):
            view(self.report, canonical(graph), self.criteria, base=self.base)

    def test_missing_duplicate_and_cyclic_dependencies_are_refused(self):
        stages = loads(self.graph)["stages"]
        with self.assertRaisesRegex(ContractError, "duplicate_operational_stage"):
            dependency_order(stages + [stages[0]])
        with self.assertRaisesRegex(ContractError, "unknown_operational_dependency"):
            dependency_order([stages[0] | {"needs": ["unknown"]}])
        with self.assertRaisesRegex(ContractError, "cyclic_operational_dependency"):
            dependency_order([stages[0] | {"needs": [stages[0]["id"]]}])
