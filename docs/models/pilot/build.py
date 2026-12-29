#!/usr/bin/env python3
"""Build the sealed preparation dossier from local catalogue metadata."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from fzkml_common import ContractError, Record, canonical, load, loads, parse_time, reference, seal, sha256
from model_manifest import gaps
from model_manifest.pilot import preflight
from observability import describe, plan_capacity

MODELS = ROOT / "docs" / "models"
ROUTES = {"generalist": "qwen3-4b", "coding": "qwen2.5-coder-7b-instruct"}
PUBLISHED_AT = "2026-12-28T00:40:00Z"


def build(*, now: str = PUBLISHED_AT) -> Record:
    if parse_time(now) < parse_time(PUBLISHED_AT):
        raise ContractError("catalogue_from_future")
    choices_path = MODELS / "choices.json"
    choices_bytes = choices_path.read_bytes()
    choices = loads(choices_bytes)
    engine = next(row for row in choices["runtimes"] if row["id"] == "vllm")
    evaluation = load((MODELS / "manifests/evaluation.json").read_bytes())
    policy_epoch = evaluation["envelope"]["policy_epoch"]
    unknown = {"value": None, "basis": "missing"}
    host = describe("metrics.host", "pilot-unknown", {
        "synthetic": False, "memory": "separate", "ram_bytes": unknown, "accelerator_bytes": unknown, "headroom_percent": 0,
        "reserved": {"ram_bytes": unknown, "accelerator_bytes": unknown}, "expires_at": PUBLISHED_AT,
    }, created_at=PUBLISHED_AT, policy_epoch=policy_epoch)
    refs = [reference("evaluation_plan", evaluation), reference("unassessed_host", host)]
    routes = []
    layouts = []
    for route, slug in ROUTES.items():
        catalogue = load((MODELS / f"candidates/{slug}.json").read_bytes())
        layout = load((MODELS / f"layouts/{slug}.json").read_bytes())
        layouts.append(layout)
        report = preflight(catalogue, route=route, now=now, policy_epoch=policy_epoch)
        refs.extend([reference("candidate", catalogue), reference("layout", layout), reference("preflight", report)])
        described = catalogue["payload"]
        parts = [row for row in described["files"] if row["role"] in ("weights", "tokenizer", "tokenizer_config", "chat_template")]
        routes.append({
            "route": route, "source": described["source"], "publisher_license": described["license"],
            "parameters": described["parameters"], "publisher_files": parts, "publisher_precision": described["stored_as"],
            "weight_format": "safetensors", "quantization": None, "catalogue_context_tokens": layout["payload"]["context_tokens"],
            "tokenizer_revision": described["source"]["revision"], "template_artifact_digest": None,
            "build_digest": None, "catalogue_gaps": gaps(catalogue), "preflight": report["payload"],
        })

    capacity = plan_capacity(host, layouts, now=now, policy_epoch=policy_epoch)
    refs.append(reference("capacity", capacity))
    gaps_by_layout = {row["layout"]: row["unknown"] for row in capacity["payload"]["builds"]}
    for route, layout in zip(routes, layouts, strict=True):
        route["capacity_gaps"] = gaps_by_layout[layout["envelope"]["digest"]]
    owner_decisions = [
        {"owner": "intake_and_rights_reviewers", "issue": 10, "requires": ["approved_acquisition", "license_review", "live_rights"]},
        {"owner": "model_builder", "issue": 11, "requires": ["artifact_verification", "base_provenance", "build_attestation"]},
        {"owner": "runtime_owner", "issue": 19, "requires": ["runtime_build", "dependency_lock", "verified_count_generation_identity"]},
        {"owner": "host_owner_and_independent_reviewer", "issue": 22, "requires": ["approved_host", "fresh_isolation_evidence"]},
        {"owner": "capacity_owner", "issue": 161, "requires": ["measured_layout", "admission_limits", "cost_cap"]},
        {"owner": "independent_evaluator", "issue": 172, "requires": ["held_out_custody", "matched_protocol", "thresholds"]},
        {"owner": "programme_owner_and_independent_reviewer", "issue": 43, "requires": ["qualification", "expiry", "activation_order", "rollback_owner"]},
    ]
    linked_inputs = (
        "docs/infra/isolation/qualify.py", "schemas/inference/attempt-1.0.0.json",
        "src/trial_replay/service.py", "src/trial_replay/replay.py",
    )
    return seal(
        kind="model.pilot_bundle", subject_id="pilot:local-specialist", purpose="evidence",
        actor={"id": "producer:model-pilot", "role": "producer"}, policy_epoch=policy_epoch, created_at=now,
        inputs=refs, outcome="NO_DECISION", reasons=["preparation_blocked"],
        invalidated_by=["candidate_changed", "runtime_changed", "host_changed", "rights_changed", "expired"],
        payload={
            "schema_version": "1.0.0", "status": "PREPARATION_BLOCKED", "authorizes_run": False,
            "routes": routes,
            "runtime": {
                "name": engine["id"], "revision": engine["revision"], "candidate_system": "linux",
                "candidate_device": "accelerator", "runtime_artifact": None, "dependency_lock": None,
                "catalogue_digest": sha256(choices_bytes),
            },
            "host": {"status": "UNASSESSED", "approved_identity": None, "measurement_expires_at": None},
            "budget": {"cost_limit_micros": None, "runtime_limit_seconds": None},
            "trial_design": {
                "arms": ["retrieval_only", "generalist", "coding"], "context_tokens": [2048, 8192, 32768],
                "sequences": [1, 2, 4, 8], "batch_tokens": [512, 2048], "measurement": ["cold", "warm"],
                "data_policy": "authorized_local_only", "evaluation_custody": "NOT_OBTAINED",
                "metrics": ["citation_validity", "unsupported_answer_rate", "abstention", "p50_p95_latency",
                            "prompt_and_output_tokens_per_second", "peak_memory", "cost_per_verified_result"],
            },
            "rollback": ["stop_new_admissions", "cancel_and_reconcile_attempts", "restore_retrieval_only",
                         "remove_local_profile", "quarantine_artifacts", "record_revocation_and_retirement"],
            "maximum_activation_expiry": None, "owner_decisions": owner_decisions,
            "interfaces": [{"path": name, "digest": sha256((ROOT / name).read_bytes())} for name in sorted(linked_inputs)],
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=PUBLISHED_AT, help="UTC time included in the sealed evidence")
    args = parser.parse_args()
    sys.stdout.buffer.write(canonical(build(now=args.as_of)) + b"\n")


if __name__ == "__main__":
    main()
