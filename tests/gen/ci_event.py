"""Synthetic runs, jobs and sidecars for the CI adapters (#25). No product data."""

import json
import sys
from pathlib import Path
from typing import Any

from support import NOW, copy, encode, reseal

ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    # adapters/ sits next to src/, not in it.
    sys.path.append(ROOT)

from adapters import core
from adapters import os as os_adapter
from fzkml_common import Record, payload_digest

COMMIT, TREE = "a" * 40, "b" * 40
CPU = core.CONTRACTS[".github/workflows/cpu.yml"]
GOVERNANCE = core.CONTRACTS[".github/workflows/governance.yml"]
CI = os_adapter.CONTRACTS[".github/workflows/ci.yml"]


def run(contract: dict[str, Any], event: str = "push", **changes: Any) -> dict[str, Any]:
    return {
        "id": 101, "run_attempt": 1,
        "repository": {"full_name": contract["repository"]}, "path": contract["workflow"]["path"], "event": event,
        "head_sha": COMMIT, "head_commit": {"tree_id": TREE}, "status": "completed",
        "conclusion": "success", **changes,
    }


def jobs(contract: dict[str, Any], event: str = "push", **conclusions: str) -> list[dict[str, Any]]:
    """What a green run looks like: expected jobs pass, the others are skipped."""
    return [
        {
            "name": job["name"], "status": "completed", "run_id": 101, "run_attempt": 1, "head_sha": COMMIT,
            "conclusion": conclusions.get(
                job["name"], "skipped" if core.expectation(job, event) == "SKIPS" else "success"),
        }
        for job in contract["jobs"]
    ]


def sidecar(contract: dict[str, Any], /, **changes: Any) -> bytes:
    body = {
        "schema_version": "1.0.0", "repository": contract["repository"], "run_id": 101, "attempt": 1,
        "commit": COMMIT, "workflow_blob": contract["workflow"]["blob"],
        "contract": payload_digest(contract), "results": [], "platform": None,
    }
    return json.dumps({**body, **changes}).encode()


def result(id: str, job: str, outcome: str = "PASS", kind: str = "test") -> dict[str, str]:
    return {"id": id, "kind": kind, "outcome": outcome, "job": job}


def platform(**changes: Any) -> dict[str, Any]:
    return {
        "toolchain": CI["platform"]["toolchain"], "firmware": CI["platform"]["firmware"][0],
        "payload_class": "kernel", "milestones": ["firmware_handoff", "kernel_banner"], **changes,
    }


CORE_RESULTS = [
    result("golden:synthetic:1", "conformance", kind="numeric"),
    result("proof:synthetic:1", "proof", kind="proof"),
    result("test:synthetic:1", "validate"),
]


def core_bundle(**options: Any) -> Record:
    settings: dict[str, Any] = {
        "workflow_blob": CPU["workflow"]["blob"], "created_at": NOW,
        "sidecar": sidecar(CPU, results=CORE_RESULTS), **options,
    }
    return core.project(run(CPU), jobs(CPU), **settings)


def os_bundle(**options: Any) -> Record:
    settings: dict[str, Any] = {
        "workflow_blob": CI["workflow"]["blob"], "created_at": NOW,
        "sidecar": sidecar(CI, results=[result("ktest:synthetic:1", "kernel / os-kernel")],
                           platform=platform()), **options,
    }
    return os_adapter.project(run(CI), jobs(CI), **settings)


def build() -> dict[str, bytes]:
    bundle = core_bundle()
    accepted, leaked = copy(bundle), copy(bundle)
    accepted["payload"]["scientific_acceptance"] = "OBTAINED"
    leaked["payload"]["environment"] = {"HOME": "synthetic"}
    return {
        "valid/core-bundle.json": encode(bundle),
        "valid/os-bundle.json": encode(os_bundle()),
        "valid/core-without-sidecar.json": encode(core_bundle(sidecar=None)),
        "invalid/schema_violation--self-accepted.json": encode(reseal(accepted)),
        "invalid/unknown_field--environment-values.json": encode(reseal(leaked)),
    }
