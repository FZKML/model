"""Integration boundaries for the sealed local preparation dossier."""

import runpy
from pathlib import Path
from unittest.mock import patch

from capacity_support import host, layout
from fzkml_common import canonical, load, sha256
from model_manifest.pilot import preflight, rehearse
from model_support import ModelWorld
from pilot_support import material_for, recorded
from support import ContractTest, copy, reseal
from trial_replay import Load, check_report, service
from trial_support import Trials, invented, mixed
from trust_support import T1

ROOT = Path(__file__).resolve().parents[1]
DOSSIER = ROOT / "docs/models/pilot"
BUNDLE = runpy.run_path(str(DOSSIER / "build.py"))
OPERATOR = runpy.run_path(str(DOSSIER / "rehearse.py"))


class PilotDossier(ContractTest):
    def test_operator_rehearsal_preserves_candidate_and_measurement_boundaries(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")) as network:
            report = OPERATOR["rehearse"]()
            coding = OPERATOR["rehearse"]("coding")
        network.assert_not_called()
        bundle = load((DOSSIER / "bundle.json").read_bytes())
        self.assertEqual(report["bundle_digest"], bundle["envelope"]["digest"])
        self.assertEqual(report["pending_owner_decisions"], bundle["payload"]["owner_decisions"])
        self.assertEqual(report["live_status"], "UNASSESSED")
        self.assertFalse(report["authorizes_run"])
        self.assertTrue(report["synthetic"])
        self.assertEqual([result["route"] for result in report["routes"]], ["generalist", "coding"])
        self.assertEqual(coding["routes"], report["routes"][1:])
        for route in report["routes"]:
            self.assertTrue(all(value is None for value in route["live_measurements"].values()))
            self.assertEqual(route["recorded"]["cold"]["status"], "REHEARSED")
            self.assertEqual(route["recorded"]["warm"]["durations_ms"]["warmup"], 7)
            self.assertEqual(route["recorded"]["cancellation"]["status"], "CANCELLED")
            self.assertTrue(all(run["teardown_verified"] for run in route["recorded"].values()))
        self.assertNotIn(b"synthetic_private_chunk", canonical(report))

    def test_seal_rebuilds_and_pins_exact_inputs(self):
        bundled = load((DOSSIER / "bundle.json").read_bytes())
        self.assertEqual(canonical(BUNDLE["build"]()) + b"\n", (DOSSIER / "bundle.json").read_bytes())
        said = bundled["payload"]
        self.assertEqual(said["status"], "PREPARATION_BLOCKED")
        self.assertEqual(said["host"]["status"], "UNASSESSED")
        self.assertIsNone(said["budget"]["cost_limit_micros"])
        self.assertFalse(said["authorizes_run"])
        for route in said["routes"]:
            self.assertEqual(route["preflight"]["status"], "UNASSESSED")
            self.assertIn("runtime_bytes/ram_bytes", route["capacity_gaps"])
            self.assertEqual(route["source"]["revision"], route["tokenizer_revision"])
            self.assertTrue(all(item["sha256"] for item in route["publisher_files"] if item["role"] == "weights"))
        for interface in said["interfaces"]:
            self.assertEqual(interface["digest"], sha256((ROOT / interface["path"]).read_bytes()))
        for key, wrong in (("authorizes_run", True), ("status", "QUALIFIED")):
            invalid = copy(bundled)
            invalid["payload"][key] = wrong
            self.refused("schema_violation", load, canonical(reseal(invalid)))

    def test_host_gate_cannot_promote_an_empty_nomination(self):
        judge = runpy.run_path(str(ROOT / "docs/infra/isolation/qualify.py"))
        outcome, failures, gaps = judge["judge"](judge["template"](), T1)
        self.assertEqual((outcome, failures), ("NO_DECISION", []))
        self.assertIn("digest of machine", gaps)

    def test_both_routes_rehearse_without_network_and_reconcile_attempt_cost(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")) as network:
            for route in ("generalist", "coding"):
                world = ModelWorld()
                self.addCleanup(world.close)
                nomination, material, _ = material_for(world, route)
                assessment = preflight(nomination, route=route, now=T1, policy_epoch=0, material=material)
                self.assertEqual(assessment["payload"]["status"], "REHEARSAL_ONLY")
                result = rehearse(assessment, counted_by=material.expected, count=31, reply=recorded(material), now=T1)
                self.assertEqual(result["status"], "REHEARSED")
            trials = Trials()
            self.addCleanup(trials.close)
            tasks = mixed(3)
            plan = trials.plan(tasks)
            scripts, reviews = invented(trials, tasks)
            observed = trials.replay(tasks, scripts, reviews, plan)
            self.addCleanup(observed.ledger.close)
            check_report(observed.report, observed.attempts)
            layouts = {arm["id"]: layout(build=arm["build"]) for arm in plan["payload"]["arms"]}
            measured = service(plan, observed, layouts, host(), Load(sequences=1, batch_tokens=512, most_waiting=2, gap_ms=100), now=T1)
        network.assert_not_called()
        self.assertGreater(len(observed.attempts), 2)
        self.assertFalse(observed.report["payload"]["eligible_for_promotion"])
        self.assertEqual({row["capacity"]["status"] for row in measured["payload"]["arms"]}, {"ASSESSED", "NOT_APPLICABLE"})
        self.assertEqual({row["queue"]["status"] for row in measured["payload"]["arms"]}, {"SIMULATED", "NOT_APPLICABLE"})
        for row in observed.report["payload"]["arms"]:
            self.assertIsNone(row["cost_per_accepted"]["value"])

    def test_single_checkpoint_comparison_runs_every_domain_on_each_arm(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")) as network:
            compare = runpy.run_path(str(DOSSIER / "compare.py"))["comparison"]
            report = compare()
            self.assertEqual(canonical(report), canonical(compare()))
        network.assert_not_called()
        self.assertEqual((report["status"], report["selected"], report["authorizes_run"]), ("UNASSESSED", None, False))
        self.assertEqual(report["protocol"]["context_tokens"], 8192)
        self.assertEqual(set(report["domains"]), {"engineering", "mathematics", "cryptographic_conformance"})
        candidates = {candidate["route"]: candidate for candidate in report["candidates"]}
        self.assertLess(candidates["generalist"]["stated_weight_bytes"], candidates["coding"]["stated_weight_bytes"])
        self.assertGreater(candidates["generalist"]["estimated_kv_bytes_at_matched_context"],
                           candidates["coding"]["estimated_kv_bytes_at_matched_context"])
        self.assertEqual({candidate["host_fit"] for candidate in candidates.values()}, {"UNASSESSED"})
        for pair in report["domains"].values():
            plan = pair["plan"]["payload"]
            self.assertEqual(plan["protocol"], sha256(canonical(report["protocol"])))
            self.assertEqual(plan["baseline"], "retrieval_only")
            self.assertEqual([arm["id"] for arm in plan["arms"]], ["retrieval_only", "generalist", "coding"])
            self.assertEqual(len({canonical(arm["settings"]) for arm in plan["arms"]}), 1)
            self.assertTrue(all(arm["mock"] for arm in plan["arms"]))
            result = pair["result"]["payload"]
            self.assertEqual(result["independent_acceptance"], "NOT_OBTAINED")
            self.assertEqual({item["finding"] for item in result["pairs"]}, {"UNASSESSED"})
