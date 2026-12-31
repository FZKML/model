"""Hosted and native results for one workload, side by side (#36). See README.md."""

from collections.abc import Mapping
from typing import Any, Protocol

from fzkml_common import ContractError, Record, reference, seal, validate, verify
from os_assurance import NOT_PUBLISHED, Acceptance, verdict
from os_assurance.boot import board_problems, check, kernel_reached, meant_to_fail

__all__ = ["CORE", "NoContract", "NumericContract", "compare", "run"]

CORE = "github.com/fzkml/fzkml"

# What must be the same before two results can be compared at all, and the refusal for each.
_MATCH = (
    ("workload", "workload_mismatch"),
    ("encoding", "encoding_mismatch"),
    ("code_registry", "code_registry_mismatch"),
    ("numeric_contract", "numeric_contract_mismatch"),
    ("fixture", "fixture_mismatch"),
    ("inputs", "input_digest_mismatch"),
    ("artifact", "artifact_mismatch"),
    ("graph", "graph_mismatch"),
    ("operators", "operators_changed"),
    ("quantization", "quantization_changed"),
    ("limits", "limits_changed"),
)


class NumericContract(Protocol):
    """Boundary to the arithmetic contracts of #29. A contract is named by its digest."""

    def supports(self, contract: str, operator: str) -> bool: ...

    def supports_dtype(self, contract: str, dtype: str) -> bool: ...


class NoContract:
    """The default until #29 publishes: no operator and no number type is known."""

    def supports(self, contract: str, operator: str) -> bool:
        return False

    def supports_dtype(self, contract: str, dtype: str) -> bool:
        return False


def _check(payload: Mapping[str, Any]) -> None:
    """Refuse a run that contradicts itself."""
    upstream = payload["upstream"]
    if upstream["repository"] != CORE:
        raise ContractError("wrong_upstream")
    if (upstream["status"] == "RELEASED") != (upstream["release"] is not None):
        raise ContractError("release_unbound")
    if (payload["role"] == "hosted") != (payload["environment"] == "host"):
        # A probe on the build host is a hosted result, whatever it was compiled for.
        raise ContractError("host_only_execution")
    if (payload["environment"] == "host") != (payload["machine_evidence"] is None):
        raise ContractError("machine_evidence_required")
    if not payload["inputs"] or payload["workload"] == "inference" and not payload["operators"]:
        raise ContractError("unbound_run")
    for field in ("inputs", "outputs"):
        names = [item["name"] for item in payload[field]]
        if len(set(names)) != len(names):
            raise ContractError("conflicting_result")
    outcome, workload = payload["outcome"], payload["workload"]
    # Since format 1.1.0 an inference runtime can refuse an input too, with a code.
    verdicts = ("ACCEPTED", "REJECTED") if payload["schema_version"] == "1.0.0" else ("ACCEPTED",)
    if outcome in verdicts and workload != "verifier" \
            or outcome == "COMPUTED" and (workload != "inference" or not payload["outputs"]):
        raise ContractError("outcome_mismatch")
    if outcome == "REJECTED" and payload["code"] is None:
        raise ContractError("outcome_mismatch")
    if workload == "inference" and payload["graph"] is None:
        raise ContractError("graph_mismatch")
    if payload["schema_version"] != "1.0.0":
        _check_named(payload)
    for key, amount in payload["used"].items():
        if amount is not None and amount > payload["limits"][key] and outcome != "RESOURCE_EXHAUSTED":
            raise ContractError("limit_exceeded")


def _check_named(payload: Mapping[str, Any]) -> None:
    """What format 1.1.0 adds: codes have a meaning, and what is missing is named."""
    if payload["code"] is not None and payload["code_registry"] is None:
        raise ContractError("code_without_registry")
    if payload["outcome"] == "ERROR" and payload["code"] is None:
        # Bad input, a full disk and a crash are different things.
        raise ContractError("unclassified_error")
    if (payload["outcome"] == "UNSUPPORTED") != bool(payload["unsupported"]):
        raise ContractError("unsupported_operation_unnamed")
    if payload["outcome"] == "UNSUPPORTED" and payload["outputs"]:
        raise ContractError("outcome_mismatch")
    if payload["workload"] == "inference" and set(payload["unsupported"]) - set(payload["operators"]):
        raise ContractError("unsupported_operation_unnamed")
    if payload["measurement"] is None and any(amount is not None for amount in payload["used"].values()):
        raise ContractError("measurement_method_missing")


def run(body: Mapping[str, Any], *, created_at: str, subject: str) -> Record:
    """Seal one execution."""
    payload = {"schema_version": "1.0.0", **body}
    if payload["schema_version"] not in ("1.0.0", "1.1.0"):
        raise ContractError("unsupported_version")
    validate(payload, f"native/run-{payload['schema_version']}.json")
    _check(payload)
    return seal(
        kind="native.run", subject_id=subject, payload=payload, purpose="evidence",
        actor={"id": "tool:conformance", "role": "producer"}, policy_epoch=0, created_at=created_at,
        outcome="NO_DECISION", reasons=["observation_only"],
        invalidated_by=["backend_changed", "fixture_changed", "upstream_changed"],
    )


def _first_difference(a: Mapping[str, Any], b: Mapping[str, Any]) -> str | None:
    if a["outcome"] != b["outcome"]:
        return "outcome"
    if a["code"] != b["code"]:
        return "code"
    if sorted(a.get("unsupported", ())) != sorted(b.get("unsupported", ())):
        return "unsupported"
    ours = {item["name"]: item["digest"] for item in a["outputs"]}
    theirs = {item["name"]: item["digest"] for item in b["outputs"]}
    # In the order the hosted run produced them, so the first is the earliest divergence.
    for name in [*ours, *(name for name in theirs if name not in ours)]:
        if ours.get(name) != theirs.get(name):
            return f"output:{name}"
    return None


def compare(
    hosted: Record, native: Record, *, machine: Record, created_at: str,
    contract: NumericContract | None = None, merged_revisions: frozenset[str] = frozenset(),
    releases: Mapping[str, str] | None = None,
    boards: Mapping[str, Mapping[str, str]] | None = None, acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """Compare one native run with its hosted reference.

    ``machine`` is the machine record of the native run (#34). ``merged_revisions``
    and ``releases`` (release name to commit) say what Core has really merged and
    released; a run's own label is checked against them. ``boards`` are the measured
    machines, as for ``classify``.
    """
    for item in (hosted, native):
        verify(item)
        if item["envelope"]["kind"] != "native.run":
            raise ContractError("unknown_kind")
        _check(item["payload"])
    verify(machine)
    a, b, where = hosted["payload"], native["payload"], machine["payload"]
    if (a["role"], b["role"]) != ("hosted", "native"):
        raise ContractError("host_only_execution")
    if a["upstream"]["revision"] != b["upstream"]["revision"]:
        raise ContractError("upstream_mismatch")
    for field, code in _MATCH:
        # Format 1.0.0 did not name every one of these. That is a gap, found below.
        if field in a and field in b and a[field] != b[field]:
            raise ContractError(code)
    known = contract or NoContract()
    if contract is not None:
        if not all(known.supports(b["numeric_contract"], name) for name in b["operators"]
                   if name not in b.get("unsupported", ())):
            raise ContractError("unsupported_operator")
        if not all(known.supports_dtype(b["numeric_contract"], item["dtype"]) for item in b["inputs"]):
            raise ContractError("unsupported_dtype")
    upstream = b["upstream"]
    for body in (a, b):
        said = body["upstream"]
        merged = said["revision"] in merged_revisions
        if said["status"] == "RELEASED" and (releases or {}).get(said["release"]) != said["revision"]:
            raise ContractError("unmerged_as_released")
        if said["status"] == "MERGED" and not merged:
            raise ContractError("unmerged_as_merged")
    if machine["envelope"]["kind"] != "machine.evidence" \
            or machine["envelope"]["digest"] != b["machine_evidence"] \
            or where["environment"] != b["environment"] or where["target"] != b["backend"]["target"]:
        raise ContractError("machine_mismatch")
    check(where)
    if where["payload_class"] != "kernel":
        raise ContractError("stub_as_kernel")

    machine_gaps = board_problems(where, boards)
    if where["termination"] != "completed":
        machine_gaps.add("machine_run_incomplete")
    if not kernel_reached(where):
        machine_gaps.add("kernel_not_reached")
    if where["tests"]["failed"]:
        machine_gaps.add("machine_tests_failed")
    if where.get("source_clean") is False:
        machine_gaps.add("source_not_clean")
    if meant_to_fail(where):
        machine_gaps.add("negative_test")

    gaps = set(machine_gaps)
    if contract is None:
        gaps.add("numeric_contract_unavailable")
    # Both labels count, so one run cannot soften what the other says about the same commit.
    gaps |= {f"upstream_{status.lower()}" for status in (a["upstream"]["status"], upstream["status"])
             if status != "RELEASED"}
    if b["environment"] != "physical":
        gaps.add("no_board_evidence")
    if b["backend"]["kind"] != a["backend"]["kind"]:
        gaps.add("backend_kind_differs")
    if b["used"]["memory_bytes"] is None or b["used"]["steps"] is None:
        gaps.add("resource_use_not_measured")
    if "1.0.0" in (a["schema_version"], b["schema_version"]):
        gaps.add("encoding_not_stated")
    elif a["measurement"] != b["measurement"]:
        # Two ways to count give two numbers. Neither says that one side needs more.
        gaps.add("resources_measured_differently")
    lacking = [name for name, body in (("hosted", a), ("native", b)) if body["outcome"] == "UNSUPPORTED"]
    if len(lacking) == 1:
        gaps.add(f"{lacking[0]}_operation_unsupported")
    unfinished = {a["outcome"], b["outcome"]} & {"RESOURCE_EXHAUSTED", "ERROR"}
    if unfinished or len(lacking) == 1:
        gaps.add("run_did_not_finish")
    difference = None if machine_gaps else _first_difference(a, b)
    if machine_gaps or unfinished or len(lacking) == 1:
        agreement = "NOT_COMPARABLE"
    else:
        agreement = "DIFFERENT" if difference else "EQUAL"
    accepted = verdict(native, acceptance)
    reasons = set(gaps)
    if accepted != "OBTAINED":
        reasons.add("independent_acceptance_missing")
    if agreement == "DIFFERENT":
        reasons.add("results_differ")
    # Stated in the record, but no obstacle to parity at this exact revision and environment.
    blocking = reasons - {"no_board_evidence", "backend_kind_differs", "upstream_merged",
                          "resources_measured_differently"}
    outcome = "FAIL" if agreement == "DIFFERENT" else "NO_DECISION" if blocking else "PASS"
    return seal(
        kind="native.parity", subject_id=native["envelope"]["subject"]["id"],
        payload={
            "schema_version": "1.0.0", "hosted": hosted["envelope"]["digest"],
            "native": native["envelope"]["digest"], "workload": b["workload"], "agreement": agreement,
            "first_mismatch": difference, "environment": b["environment"],
            "backend": {"hosted": a["backend"]["id"], "native": b["backend"]["id"],
                        "native_kind": b["backend"]["kind"]},
            "upstream": {"revision": upstream["revision"], "status": upstream["status"]},
            "gaps": sorted(gaps), "independent_acceptance": accepted,
        },
        purpose="evidence", actor={"id": "tool:conformance", "role": "producer"}, policy_epoch=0,
        created_at=created_at,
        inputs=[reference("hosted", hosted), reference("machine", machine), reference("native", native)],
        outcome=outcome, reasons=reasons or {"parity_accepted"},
        invalidated_by=["backend_changed", "fixture_changed", "kernel_changed", "numeric_contract_changed",
                        "upstream_changed"],
    )
