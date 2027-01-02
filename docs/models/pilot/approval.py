#!/usr/bin/env python3
"""Render an owner request from the sealed pilot dossier and pinned public metadata."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from fzkml_common import ContractError, Record, canonical, load, reference, verify

DOSSIER = Path(__file__).with_name("bundle.json")
CATALOGUES = DOSSIER.parent.parent / "candidates"
GIB = 1 << 30


def approval_request(bundle: Record, catalogues: list[Record]) -> dict:
    verify(bundle)
    plan = bundle["payload"]
    if bundle["envelope"]["kind"] != "model.pilot_bundle" or plan["status"] != "PREPARATION_BLOCKED":
        raise ContractError("pilot_bundle_changed")

    pins = {item["id"]: item for item in bundle["envelope"]["inputs"] if item["role"] == "candidate"}
    candidates = {}
    for record in catalogues:
        verify(record)
        envelope = record["envelope"]
        identity = envelope["subject"]["id"]
        if identity not in pins:
            continue
        if (
            envelope["kind"] != "model.candidate" or reference("candidate", record) != pins[identity]
            or identity in candidates
        ):
            raise ContractError("candidate_mismatch")
        candidates[identity] = record["payload"]
    if candidates.keys() != pins.keys() or len(candidates) != len(plan["routes"]):
        raise ContractError("candidate_mismatch")

    by_source = {canonical(candidate["source"]): (identity, candidate) for identity, candidate in candidates.items()}
    models = []
    for route in plan["routes"]:
        match = by_source.pop(canonical(route["source"]), None)
        if match is None:
            raise ContractError("candidate_mismatch")
        identity, candidate = match
        files = [item for item in candidate["files"] if item["role"] is not None]
        if any(item["size"] is None or not (item["sha256"] or item["git_blob"]) for item in files):
            raise ContractError("candidate_metadata_missing")
        models.append({
            "route": route["route"], "source": route["source"], "publisher_license": candidate["license"],
            "catalogue_digest": pins[identity]["digest"], "files": files,
            "acquisition_bytes": sum(item["size"] for item in files),
            "effective_template_digest": route["template_artifact_digest"],
            "verified_build_digest": route["build_digest"],
            "catalogue_gaps": route["catalogue_gaps"],
        })

    # Plan for a quarantined copy and a separate verified copy of each file.
    # This leaves runtime images, dependency caches and test evidence to separate budgets.
    artifact_floor = 2 * sum(model["acquisition_bytes"] for model in models)
    artifact_ceiling = 64 * GIB
    if artifact_floor > artifact_ceiling:
        raise ContractError("proposal_storage_exceeded")

    return {
        "schema_version": "1.0.0", "bundle_digest": bundle["envelope"]["digest"],
        "status": "APPROVAL_REQUIRED", "authorizes_acquisition": False, "authorizes_run": False,
        "independent_acceptance": "NOT_OBTAINED", "selected_checkpoint": None,
        "models": models, "runtime": plan["runtime"], "reviewers": plan["owner_decisions"],
        "proposed_bounds": {
            "host": {"system": "linux", "accelerators": 1, "ram_bytes_floor": 32 * GIB,
                     "accelerator_bytes_floor": 24 * GIB, "measured_identity": None},
            "model_storage": {"minimum_bytes_for_two_copies": artifact_floor, "maximum_bytes": artifact_ceiling},
            "pilot_wall_seconds": 3600, "approval_lifetime_hours": 72,
            "total_cost_ceiling": {"currency": "USD", "micros": 25_000_000},
            "context_tokens": 8192, "batch_tokens": 512, "output_tokens": 256, "active_sequences": 1,
        },
        "requested_operations": {
            "intake": ["acquire_exact_files_into_quarantine", "store", "verify"],
            "separate_pilot_order": ["local_evaluation", "record_redacted_measurements", "cancel", "teardown"],
        },
        "required_decision_values": [
            "authorized_principal", "exact_files_and_permitted_destinations", "approved_quarantine_path",
            "license_and_live_rights_receipts", "verified_build_and_template_digests", "runtime_image_and_lock",
            "complete_training_data_and_base_manifest_evidence",
            "approved_host_identity_and_measurements", "evaluator_custody_and_thresholds",
            "approved_caps_and_expiry", "reviewer_and_rollback_appointments",
        ],
        "rollback": plan["rollback"],
    }


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    bundle = load(DOSSIER.read_bytes())
    catalogues = [load(path.read_bytes()) for path in sorted(CATALOGUES.glob("*.json"))]
    sys.stdout.buffer.write(canonical(approval_request(bundle, catalogues)) + b"\n")


if __name__ == "__main__":
    main()
