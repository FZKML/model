"""Exact artifacts and immutable federation comparison inputs, all synthetic."""

from pathlib import Path
from unittest.mock import patch

from fzkml_common import canonical, payload_digest, sha256
from reproduction import compare, differences, missing
from reproduction.federated import OUTPUT, compare_attempts, prepare, record_attempt
from support import NOW, ContractTest, copy, digest
import toy_reproduction as toy


ROOT = Path(__file__).resolve().parents[1]


def recorded_manifest():
    pins = {"name": "balanced", "code": digest("a"), "configuration": digest("b"), "model": digest("c"),
            "train": digest("d"), "holdout": digest("e"), "seeds": [1, 2], "installed_dependencies": digest("f")}
    return toy.manifest(schema_version="1.1.0", experiment=pins,
                        randomness=[{"purpose": f"seed_{i}", "seed": value} for i, value in enumerate(pins["seeds"])],
                        inputs=[{"id": f"synthetic:{split}", "digest": pins[split],
                                 "split": {"name": "test" if split == "holdout" else split, "digest": pins[split]}}
                                for split in ("train", "holdout")])


def stored():
    manifest = recorded_manifest()
    plan = toy.protocol(manifest, outputs=[{"name": OUTPUT, "expected": None, "rule": "exact_bytes", "tolerance": None}])
    artifact = canonical({"synthetic": True, "score": 100})
    runs = [toy.run(plan, slot, manifest) for slot in ("clean-1", "clean-2", "rerun")]
    for run in runs:
        run["outputs"] = [{"name": OUTPUT, "digest": sha256(artifact), "values": None}]
    return manifest, plan, runs, artifact


class FederationReruns(ContractTest):
    def test_two_successes_in_one_slot_cannot_establish_byte_replay(self):
        manifest, plan, runs, artifact = stored()
        repeated_slot = copy(runs[0])
        repeated_slot["attempt"] = 2
        packet = {"scenario": "balanced", "manifest": manifest, "protocol": plan}
        report = compare_attempts(packet, [(runs[0], artifact), (repeated_slot, artifact)], at=NOW)
        self.assertFalse(report["same_verified_bytes"])
        self.assertEqual(report["independent_acceptance"], "NOT_OBTAINED")

    def test_artifacts_are_required_for_each_attempt_separately(self):
        manifest, plan, runs, artifact = stored()
        report = compare_attempts({"scenario": "balanced", "manifest": manifest, "protocol": plan},
                                  [(run, artifact) for run in runs], at=NOW)
        self.assertTrue(report["same_verified_bytes"])
        self.assertEqual(report["independent_acceptance"], "NOT_OBTAINED")
        self.assertEqual(report["delta"]["findings"][1]["status"], "agrees")
        available = {(payload_digest(run), OUTPUT): artifact for run in runs[:2]}
        incomplete = compare(plan, [manifest], runs, at=NOW, artifacts=available)
        self.assertEqual(incomplete["findings"][1]["status"], "no_evidence")
        self.assertIn("output_bytes_missing", {row["code"] for row in incomplete["problems"]})
        available[(payload_digest(runs[2]), OUTPUT)] = b"different bytes"
        corrupt = compare(plan, [manifest], runs, at=NOW, artifacts=available)
        self.assertIn("output_bytes_changed", {row["code"] for row in corrupt["problems"]})

    def test_model_configuration_and_holdout_changes_need_new_comparison(self):
        for field in ("code", "model", "configuration", "installed_dependencies"):
            with self.subTest(field=field):
                manifest, plan, runs, artifact = stored()
                changed = copy(manifest)
                changed["experiment"][field] = digest("1")
                runs[2]["manifest"] = payload_digest(changed)
                self.assertEqual(differences(manifest, changed), ["experiment"])
                value = compare(plan, [manifest, changed], runs, at=NOW,
                                artifacts={(payload_digest(run), OUTPUT): artifact for run in runs})
                self.assertEqual(value["findings"][1]["status"], "not_comparable")
        manifest = recorded_manifest()
        manifest["experiment"]["holdout"] = digest("1")
        self.assertIn("experiment_split_mismatch", missing(manifest))
        manifest["randomness"].pop()
        self.assertIn("experiment_seeds_mismatch", missing(manifest))

    def test_numeric_claim_must_match_held_bytes(self):
        manifest, plan, runs, _ = stored()
        artifact = canonical([1, 2])
        for run in runs:
            run["outputs"] = [{"name": OUTPUT, "digest": sha256(artifact), "values": [1, 3]}]
        found = compare(plan, [manifest], runs, at=NOW, artifacts={(payload_digest(run), OUTPUT): artifact for run in runs})
        self.assertIn("output_values_differ", {reason["code"] for reason in found["problems"]})

    def test_prepare_is_blinded_and_environment_drift_refuses_execution(self):
        package = prepare(ROOT, "balanced")
        self.assertEqual(package["protocol"]["outputs"][0]["expected"], None)
        self.assertIsNone(package["protocol"]["approval"])
        self.assertEqual(package["manifest"]["experiment"]["name"], "balanced")
        stale = copy(package)
        stale["manifest"]["experiment"]["model"] = digest("1")
        stale["protocol"]["manifest"] = payload_digest(stale["manifest"])
        with patch("reproduction.federated.subprocess.run") as worker:
            # Patch the manifest separately so the guard cannot accidentally run even a local Git command.
            with patch("reproduction.federated.manifest", return_value=package["manifest"]):
                self.refused("experiment_environment_changed", record_attempt, ROOT, stale, "clean-1", "synthetic:first", 1)
            worker.assert_not_called()
