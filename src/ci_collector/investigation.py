"""Summarize one verified receipt as a sealed, offline investigation."""

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, canonical, load, reference, seal, verify
from fzkml_common.canonical import MAX_BYTES

from .collect import artifact_attempt_unknown

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_CONCLUSIONS = {"cancelled": "CANCELLATION", "timed_out": "TIMEOUT", "startup_failure": "INFRASTRUCTURE"}
_FAULT_CONCLUSIONS = {"failure", *_CONCLUSIONS}
_PHASES = {
    "compile": "COMPILATION",
    "cargo build": "COMPILATION",
    "run tests": "TEST",
    "cargo test": "TEST",
    "validate schema": "SCHEMA",
    "install dependencies": "DEPENDENCY",
    "check resource limits": "RESOURCE_LIMIT",
    "set up job": "INFRASTRUCTURE",
}
_COLLECTION_ISSUES = {
    "artifact_attempt_invalid", "artifact_expired", "artifact_from_another_run", "artifact_page_missing",
    "artifact_source_unknown", "check_from_another_commit", "check_page_missing", "earlier_attempt_incomplete",
    "job_and_check_differ", "job_from_another_attempt", "job_page_missing", "run_not_finished",
}


def _finding(
    unit: dict[str, Any], job: int | None = None, step: int | None = None,
) -> dict[str, Any] | None:
    conclusion = unit["conclusion"]
    if unit["status"] != "completed" or conclusion not in _FAULT_CONCLUSIONS:
        return None
    if conclusion in _CONCLUSIONS:
        category, basis = _CONCLUSIONS[conclusion], "SOURCE_CONCLUSION"
    else:
        phase = _PHASES.get(unit["name"].strip().lower()) if step is not None else None
        category, basis = (phase, "STEP_LABEL") if phase else ("UNCLASSIFIED", "SOURCE_CONCLUSION")
    return {"job_id": job, "step": step, "conclusion": conclusion, "category": category, "basis": basis}


def investigate(record: Record, *, expected_head: str | None = None) -> Record:
    """Bind observations and phase hints to one exact receipt, with no free text."""
    verify(record)
    envelope = record["envelope"]
    if envelope["kind"] != "ci_receipt.receipt":
        raise ContractError("unknown_kind")
    receipt = record["payload"]
    run, collection = receipt["run"], receipt["collection"]
    repo_id, workflow_id = receipt["repository"]["id"], receipt["workflow"]["id"]
    subject = f"github:{repo_id}:workflow:{workflow_id}:run:{run['id']}:attempt:{run['attempt']}"
    if envelope["subject"]["id"] != subject or run["attempt"] > run["latest_attempt"]:
        raise ContractError("contradictory_receipt")
    complete = collection["state"] == "COMPLETE"
    if complete != (not collection["problems"]) or complete and run["status"] != "completed":
        raise ContractError("contradictory_receipt")
    if expected_head is not None and (not isinstance(expected_head, str) or not _SHA.fullmatch(expected_head)):
        raise ContractError("schema_violation")

    findings = []
    if collection["state"] != "CONTRADICTORY":
        findings.append(_finding(run))
        for job in sorted(receipt["jobs"], key=lambda item: item["id"]):
            findings.append(_finding(job, job["id"]))
            for step in sorted(job["steps"], key=lambda item: item["number"]):
                findings.append(_finding(step, job["id"], step["number"]))
    comparison = "UNKNOWN" if expected_head is None else "MATCH" if expected_head == receipt["commit"] else "DIFFERENT"

    return seal(
        kind="ci_receipt.investigation",
        subject_id=subject,
        payload={
            "schema_version": "1.0.0",
            "receipt": envelope["digest"],
            "repository_id": repo_id,
            "workflow_id": workflow_id,
            "run_id": run["id"],
            "attempt": run["attempt"],
            "commit": receipt["commit"],
            "expected_head": expected_head,
            "head_comparison": comparison,
            "superseded_at_observation": run["attempt"] < run["latest_attempt"],
            "source_conclusion": run["conclusion"],
            "collection": collection["state"],
            "collection_issues": sorted(_COLLECTION_ISSUES.intersection(collection["problems"])),
            "artifact_count": len(receipt["artifacts"]),
            "artifact_attempt_unknown": artifact_attempt_unknown(receipt),
            "findings": [item for item in findings if item is not None],
            "independent_acceptance": "NOT_OBTAINED",
        },
        purpose="evidence",
        actor={"id": "tool:ci-investigation", "role": "producer"},
        policy_epoch=envelope["policy_epoch"],
        created_at=receipt["observed_at"],
        inputs=[reference("receipt", record)],
        outcome="NO_DECISION",
        reasons=["producer_investigation_only"],
        invalidated_by=["artifact_expired", "input_changed", "newer_attempt", "source_commit_changed"],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--expected-head")
    args = parser.parse_args()
    try:
        # The shared loader bounds accepted records. Read only slightly beyond that bound.
        with args.receipt.open("rb") as stream:
            receipt = load(stream.read(MAX_BYTES + 1))
        report = investigate(receipt, expected_head=args.expected_head)
    except ContractError as error:
        print(error.code, file=sys.stderr)
        return 2
    except OSError:
        print("receipt_unavailable", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(canonical(report) + b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
