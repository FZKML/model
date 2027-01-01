"""Turn run metadata and an optional sidecar into one sanitized record.

Shared by the Core and OS adapters. Input is data from a public repository:
only the fields named here are read, and none of their text is trusted.
"""

import json
import re
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, loads, payload_digest, seal, validate

Contract = dict[str, Any]

SIDECAR = "ci_event/sidecar-1.0.0.json"
MAX_SIDECAR_BYTES = 64 << 10
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")

# Known credential shapes, key blocks, private protocol material, and a marker for tests.
_SECRET = re.compile(
    r"gh[opsur]_[A-Za-z0-9]{16}|github_pat_|glpat-|xox[abprs]-|AKIA[0-9A-Z]{12}|sk-[A-Za-z0-9_-]{16}"
    r"|-----BEGIN |eyJ[A-Za-z0-9_-]{8,}\.eyJ|(?:password|passwd|secret|token|api_?key)\s*[=:]\s*\S"
    r"|synthetic[-_ ]secret|\bwitness\s*[=:]",
    re.IGNORECASE,
)


def refuse_secrets(value: Any) -> None:
    """Raise before anything is stored. The error never repeats the text."""
    if isinstance(value, str):
        if _SECRET.search(value):
            raise ContractError("secret_marker")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            refuse_secrets(key)
            refuse_secrets(item)
    elif isinstance(value, list):
        for item in value:
            refuse_secrets(item)


def load_contracts(path: Path) -> dict[str, Contract]:
    """Contracts by workflow path, each checked against its schema."""
    contracts = {}
    for item in json.loads(path.read_text(encoding="utf-8")):
        validate(item, "ci_event/contract-1.0.0.json")
        contracts[item["workflow"]["path"]] = item
    return contracts


def stale(contracts: Iterable[Contract], checkout: str | Path) -> list[str]:
    """Workflow files whose bytes at the checkout's HEAD differ from the contract."""
    found = set()
    for contract in contracts:
        for item in (contract["workflow"], *contract["called"]):
            done = subprocess.run(
                ["git", "-C", str(checkout), "rev-parse", "--verify", "-q", f"HEAD:{item['path']}"],
                capture_output=True, text=True, check=False,
            )
            if done.stdout.strip() != item["blob"]:
                found.add(item["path"])
    return sorted(found)


def workflow_path(run: Any) -> str:
    if not isinstance(run, Mapping):
        raise ContractError("malformed_metadata")
    return str(run.get("path")).split("@")[0]


def expectation(job: Mapping[str, Any], event: str, lanes: Mapping[str, bool] | None = None) -> str:
    """RUNS, SKIPS or UNKNOWN for a job on an event.

    ``lanes`` is the classifier's plan, when someone recomputed it. Metadata
    does not carry it, so without one a conditional lane stays UNKNOWN.
    """
    if event in job["runs_on"]:
        return "RUNS"
    if event not in job["may_run_on"]:
        return "SKIPS"
    if event == "pull_request" and lanes is not None and job["lane"] in lanes:
        return "RUNS" if lanes[job["lane"]] else "SKIPS"
    return "UNKNOWN"


def read_sidecar(data: bytes, contract: Contract, run: Mapping[str, Any]) -> dict[str, Any]:
    """A sidecar that is well formed, for this attempt, and free of contradictions."""
    if len(data) > min(MAX_SIDECAR_BYTES, contract["max_sidecar_bytes"]):
        raise ContractError("too_large")
    sidecar = loads(data)
    refuse_secrets(sidecar)
    validate(sidecar, SIDECAR)
    if sidecar["contract"] != payload_digest(contract):
        raise ContractError("contract_mismatch")
    if sidecar["workflow_blob"] != contract["workflow"]["blob"]:
        raise ContractError("workflow_mismatch")
    if (
        sidecar["repository"] != contract["repository"]
        or sidecar["run_id"] != run["id"]
        or sidecar["attempt"] != run["run_attempt"]
        or sidecar["commit"] != run["head_sha"]
    ):
        raise ContractError("wrong_run")
    seen: dict[str, Any] = {}
    for result in sidecar["results"]:
        if result["id"] in seen:
            same = seen[result["id"]] == result
            raise ContractError("duplicate_result" if same else "conflicting_result")
        seen[result["id"]] = result
    known = {job["name"]: job for job in contract["jobs"]}
    for result in sidecar["results"]:
        if result["job"] not in known:
            raise ContractError("unknown_job")
        # A job that only confirms something is unavailable cannot report a pass.
        if known[result["job"]]["family"] == "unavailable" and result["outcome"] == "PASS":
            raise ContractError("unavailable_reported_as_pass")
    platform, expected = sidecar["platform"], contract["platform"]
    if platform is not None:
        if expected is None:
            raise ContractError("platform_mismatch")
        if platform["toolchain"] != expected["toolchain"]:
            raise ContractError("toolchain_mismatch")
        if platform["firmware"] not in expected["firmware"]:
            raise ContractError("firmware_mismatch")
    return dict(sidecar)


def _findings(
    jobs: list[dict[str, Any]], results: list[dict[str, Any]], conclusion: Any, expected: set[str]
) -> list[str]:
    found = set()
    if expected - {job["name"] for job in jobs}:
        found.add("expected_job_missing")
    by_name = {job["name"]: job for job in jobs}
    for job in jobs:
        if job["expected"] == "RUNS" and job["conclusion"] == "skipped":
            found.add("expected_job_skipped")
        if job["expected"] == "SKIPS" and job["conclusion"] == "skipped":
            found.add("conditional_job_skipped")
        if job["conclusion"] == "failure" and conclusion == "success":
            found.add("job_failed_in_green_run")
        if job["conclusion"] not in ("failure", "skipped", "success") and conclusion == "success":
            found.add("job_not_finished_in_green_run")
        if job["family"] == "unavailable" and job["conclusion"] == "success":
            found.add("green_job_means_unavailable")
    for result in results:
        reported = by_name.get(result["job"], {}).get("conclusion")
        if result["outcome"] == "FAIL" and reported == "success":
            found.add("failed_result_in_green_job")
        if result["outcome"] == "PASS" and reported != "success":
            found.add("passed_result_without_green_job")
    return sorted(found)


def project(
    run: Mapping[str, Any],
    jobs: Iterable[Mapping[str, Any]],
    contract: Contract,
    *,
    workflow_blob: str,
    created_at: str,
    sidecar: bytes | None = None,
    lanes: Mapping[str, bool] | None = None,
    gaps: Iterable[str] = (),
) -> Record:
    """Project one attempt. ``run`` and ``jobs`` use the field names of GitHub's REST API.

    A missing or refused sidecar only changes ``telemetry``. The workflow and job
    status is always the source's own.
    """
    try:
        return _project(run, jobs, contract, workflow_blob, created_at, sidecar, lanes, gaps)
    except (KeyError, TypeError, AttributeError):
        raise ContractError("malformed_metadata") from None


def _project(
    run: Mapping[str, Any], jobs: Iterable[Mapping[str, Any]], contract: Contract, workflow_blob: str,
    created_at: str, sidecar: bytes | None, lanes: Mapping[str, bool] | None, gaps: Iterable[str],
) -> Record:
    if run["path"].split("@")[0] != contract["workflow"]["path"]:
        raise ContractError("contract_mismatch")
    if run["repository"]["full_name"].lower() != contract["repository"].lower():
        raise ContractError("wrong_repository")
    if workflow_blob != contract["workflow"]["blob"]:
        raise ContractError("workflow_mismatch")
    if not _COMMIT.match(run["head_sha"]):
        raise ContractError("schema_violation", "run/head_sha")
    known = {job["name"]: job for job in contract["jobs"]}
    callers = {job["caller"] for job in contract["jobs"] if job["caller"]}
    rows: list[dict[str, Any]] = []
    for job in jobs:
        if (job["run_id"], job["run_attempt"], job["head_sha"]) \
                != (run["id"], run["run_attempt"], run["head_sha"]):
            raise ContractError("wrong_run")
        if any(row["name"] == job["name"] for row in rows):
            raise ContractError("duplicate_job")
        spec = known.get(job["name"])
        if spec is None and not (job["name"] in callers and job["conclusion"] == "skipped"):
            raise ContractError("unknown_job")
        # A lane that was not called shows up once, under its caller's name.
        spec = spec or next(item for item in contract["jobs"] if item["caller"] == job["name"])
        rows.append({
            "name": job["name"], "family": spec["family"], "lane": spec["lane"],
            "expected": expectation(spec, run["event"], lanes),
            "status": job["status"], "conclusion": job["conclusion"],
        })
    rows.sort(key=lambda row: str(row["name"]))

    accepted: dict[str, Any] = {"results": [], "platform": None}
    telemetry = {"status": "ABSENT", "reason": "no_sidecar"}
    if sidecar is not None:
        try:
            accepted = read_sidecar(sidecar, contract, run)
            telemetry = {"status": "ACCEPTED", "reason": "matches_contract"}
        except ContractError as error:
            telemetry = {"status": "REJECTED", "reason": error.code}
    results = sorted(accepted["results"], key=lambda item: str(item["id"]))
    seen = {row["name"] for row in rows}
    expected = {
        item["name"] for item in contract["jobs"]
        if expectation(item, run["event"], lanes) == "RUNS" and item["caller"] not in seen
    }
    payload = {
        "schema_version": "1.0.0",
        "repository": contract["repository"],
        "run_id": run["id"],
        "attempt": run["run_attempt"],
        "event": run["event"],
        "commit": run["head_sha"],
        "tree": run["head_commit"]["tree_id"],
        "workflow": {key: contract["workflow"][key] for key in ("path", "blob")},
        "contract": payload_digest(contract),
        "workflow_status": {"status": run["status"], "conclusion": run["conclusion"]},
        "jobs": rows,
        "results": results,
        "platform": accepted["platform"],
        "telemetry": telemetry,
        "findings": _findings(rows, results, run["conclusion"], expected),
        "producer_gaps": sorted({*gaps, *(() if sidecar is not None else ("no_sidecar_published",))}),
        "scientific_acceptance": "NOT_OBTAINED",
    }
    refuse_secrets(payload)
    return seal(
        kind="ci_event.projection",
        subject_id=f"github:{contract['repository']}:run:{run['id']}:attempt:{run['run_attempt']}",
        payload=payload,
        purpose="evidence",
        actor={"id": "tool:ci-adapter", "role": "producer"},
        policy_epoch=0,
        created_at=created_at,
        outcome="NO_DECISION",
        reasons=["projection_only"],
        invalidated_by=["contract_changed", "newer_attempt", "source_commit_changed", "workflow_changed"],
    )
