"""Compare timings for the same synthetic recorded verification workload."""

import re
from collections.abc import Sequence
from typing import Any

from fzkml_common import ContractError, Record, payload_digest, sha256

from .grade import seal_report

_SYSTEM = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_ACTOR = {"id": "tool:conformance-cost", "role": "producer"}


def verification_cost(
    suite: Record,
    run: Record,
    case: str,
    *,
    system: str,
    artifact: bytes,
    environment: bytes,
    timing_protocol: bytes,
    samples_ns: Sequence[int],
    at: str,
) -> dict[str, Any]:
    """Describe timings supplied by the caller. Equal workload digests permit comparison."""
    if type(system) is not str or not _SYSTEM.fullmatch(system) or any(
        type(part) is not bytes or not 1 <= len(part) <= 1 << 20
        for part in (artifact, environment, timing_protocol)
    ):
        raise ContractError("invalid_measurement_scope")
    if not 1 <= len(samples_ns) <= 4096 or any(
        type(value) is not int or not 1 <= value <= 86_400_000_000_000 for value in samples_ns
    ):
        raise ContractError("invalid_timing_samples")

    report = seal_report(suite, run, actor=_ACTOR, created_at=at)
    [verification] = [row for row in report["payload"]["axes"] if row["axis"] == "proof_verification"]
    payload = run["payload"]
    receipt = next((row for row in payload["receipts"] if row["case"] == case), None)
    if (verification["status"] != "agrees" or receipt is None or receipt["result"] != "verified"
            or payload["relation"] is None or payload["key"] is None):
        raise ContractError("verification_not_comparable")

    scope = {
        "operation": "verify",
        "system": system,
        "suite": payload["suite"],
        "case": case,
        "relation": receipt["relation"],
        "key": receipt["key"],
        "public_inputs": payload_digest({"public_inputs": receipt["public_inputs"]}),
        "artifact": sha256(artifact),
        "environment": sha256(environment),
        "timing_protocol": sha256(timing_protocol),
        "target": payload["configuration"]["target"],
    }
    ordered = sorted(samples_ns)
    count = len(ordered)
    return {
        "schema_version": "1.0.0",
        "scope": scope,
        "workload": payload_digest(scope),
        "run": run["envelope"]["digest"],
        "report": report["envelope"]["digest"],
        "verifier": receipt["verifier"],
        "implementation": dict(payload["implementation"]),
        "configuration": {**payload["configuration"], "flags": list(payload["configuration"]["flags"])},
        "samples_ns": list(samples_ns),
        "p50_ns": ordered[(50 * count + 99) // 100 - 1],
        "p95_ns": ordered[(95 * count + 99) // 100 - 1],
        "independent_review": "NOT_OBTAINED",
    }
