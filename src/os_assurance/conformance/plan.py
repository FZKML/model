"""What a native implementation has to reproduce, written down before it runs, and what it did.

A plan names the exact fixtures, encoding, error codes and limits at one Core commit. ``conformance``
goes through it case by case. Neither runs anything.
"""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from fzkml_common import ContractError, Record, payload_digest, reference, seal, sha256, verify
from os_assurance import NOT_PUBLISHED, Acceptance
from os_assurance.boot import machine_name

from . import CORE, NumericContract, compare

__all__ = ["conformance", "plan", "verifier_plan"]

_SET = "specs/vectors/pilot-a1"
_CONTRACT = "specs/contribution-envelope-v1.json"
_CODES = "specs/rejection-codes-v1.json"
_NEGATIVE = ("REJECTED", "UNSUPPORTED")
# What must be the same in a run as in the plan, and why the run is left out if not.
_BOUND = (("workload", "workload_mismatch"), ("numeric_contract", "numeric_contract_mismatch"),
          ("artifact", "artifact_mismatch"), ("encoding", "encoding_mismatch"),
          ("code_registry", "code_registry_mismatch"), ("limits", "limits_changed"))


def _tool(kind: str, subject: str, payload: dict[str, Any], **options: Any) -> Record:
    return seal(kind=kind, subject_id=subject, payload=payload, purpose="evidence",
                actor={"id": "tool:conformance", "role": "producer"}, policy_epoch=0, **options)


def plan(body: Mapping[str, Any], *, created_at: str, subject: str) -> Record:
    """Seal a plan. It needs a case that has to be refused, and no case twice."""
    payload = {"schema_version": "1.0.0", **body}
    record = _tool("native.plan", subject, payload, created_at=created_at, outcome="NO_DECISION",
                   reasons=["plan_only"], invalidated_by=["fixture_changed", "upstream_changed"])
    _check_plan(record["payload"])
    return record


def _check_plan(payload: Mapping[str, Any]) -> None:
    if payload["upstream"]["repository"] != CORE:
        raise ContractError("wrong_upstream")
    names = [item["case"] for item in payload["cases"]]
    fixtures = [item["fixture"] for item in payload["cases"]]
    if len(set(names)) != len(names) or len(set(fixtures)) != len(fixtures):
        raise ContractError("duplicate_case")
    outcomes = {item["outcome"] for item in payload["cases"]}
    if not outcomes & set(_NEGATIVE):
        raise ContractError("no_negative_case")
    if not outcomes - set(_NEGATIVE):
        raise ContractError("no_positive_case")
    good = {"verifier": "ACCEPTED", "inference": "COMPUTED"}[payload["workload"]]
    for item in payload["cases"]:
        if item["outcome"] in ("ACCEPTED", "COMPUTED") and (item["outcome"] != good or item["code"] is not None):
            raise ContractError("outcome_mismatch")
        if item["outcome"] == "REJECTED" and (item["code"] is None or payload["code_registry"] is None):
            raise ContractError("outcome_mismatch")
    if set(payload["codes_without_case"]) & {item["code"] for item in payload["cases"]}:
        raise ContractError("contradictory_coverage")


def _json(read: Callable[[str], bytes | None], path: str) -> tuple[Any, bytes]:
    data = read(path)
    if data is None:
        raise ContractError("fixture_missing")
    try:
        return json.loads(data), data
    except ValueError:
        raise ContractError("malformed_metadata") from None


def verifier_plan(
    commit: str, read: Callable[[str], bytes | None], *, numeric_contract: str, artifact: str,
    limits: Mapping[str, int], repeats: int, created_at: str,
) -> Record:
    """The plan for Core's pilot-a1 vectors. ``read`` returns a file of exactly ``commit``, or None.

    Every vector file has to match the digest in Core's own manifest. ``artifact`` is the digest of
    the public key registry and round the verifier is given.
    """
    try:
        listing, _ = _json(read, f"{_SET}/manifest.json")
        contract, contract_bytes = _json(read, _CONTRACT)
        registry, registry_bytes = _json(read, _CODES)
        if listing["envelope_contract"] != _CONTRACT or listing["rejection_codes"] != _CODES:
            raise ContractError("fixture_mismatch")
        known = {item["code"] for item in registry["codes"]}
        files = {item["path"]: "sha256:" + item["sha256"] for item in listing["files"]}
        vectors = [(str(item["name"]), item["expected_code"], item["expected_exit"], item["note"])
                   for item in listing["vectors"]]
        order = [(str(check), str(code)) for check, code in contract["check_order"]]
        reachable = {code for _, code in order} & known
    except ContractError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ContractError("malformed_metadata") from None
    for path, stated in files.items():
        data = read(f"{_SET}/{path}")
        if data is None:
            raise ContractError("fixture_missing")
        if sha256(data) != stated:
            raise ContractError("fixture_mismatch")
    shared = [{"name": "keys", "digest": payload_digest({k: v for k, v in files.items() if k.startswith("keys/")})},
              {"name": "round", "digest": files.get("round.json")}]
    cases, limitations = [], []
    for name, code, exit_code, note in vectors:
        envelope = files.get(f"{name}/envelope.json")
        if envelope is None:
            # Core's test makes this one while it runs. Without bytes there is nothing to pin.
            limitations.append(f"No file for the vector {name}, so it is not a case")
            continue
        if (exit_code, code == "accepted") not in ((0, True), (3, False)) or exit_code and code not in known:
            raise ContractError("unknown_code")
        inputs = [{"name": item["name"], "digest": item["digest"], "dtype": "bytes", "shape": []}
                  for item in [{"name": "envelope", "digest": envelope}, *shared]]
        cases.append({
            "case": name, "inputs": inputs, "fixture": payload_digest(inputs),
            "outcome": "REJECTED" if exit_code else "ACCEPTED", "code": code if exit_code else None, "note": note,
        })
    if not {item["code"] for item in cases} - reachable - {None}:
        # An implementation that leaves these checks out would still pass every case.
        limitations += [f"No case is refused by: {check}" for check, code in order if code not in known]
    return plan({
        "workload": "verifier", "upstream": {"repository": CORE, "revision": commit},
        "numeric_contract": numeric_contract, "artifact": artifact,
        "encoding": {"id": "contribution-envelope-v1", "specification": sha256(contract_bytes)},
        "code_registry": sha256(registry_bytes), "limits": dict(limits), "repeats": repeats, "cases": cases,
        "codes_without_case": sorted(reachable - {item["code"] for item in cases}), "limitations": limitations,
    }, created_at=created_at, subject=f"native:plan:{commit}")


def _outside(body: Mapping[str, Any], agreed: Mapping[str, Any], cases: Mapping[str, Mapping[str, Any]]) -> str | None:
    """Why a run is not about this plan."""
    if body["schema_version"] == "1.0.0":
        return "encoding_not_stated"
    if body["upstream"]["revision"] != agreed["upstream"]["revision"]:
        return "upstream_mismatch"
    for field, reason in _BOUND:
        if body[field] != agreed[field]:
            return reason
    case = cases.get(body["fixture"]["id"])
    if case is None:
        return "case_not_in_plan"
    if body["fixture"]["digest"] != case["fixture"] or body["inputs"] != case["inputs"]:
        return "fixture_mismatch"
    return None


def _answer(body: Mapping[str, Any]) -> tuple[Any, ...]:
    return (body["outcome"], body["code"], tuple(sorted(body["unsupported"])), tuple((item["name"], item["digest"]) for item in body["outputs"]))


def _expected(body: Mapping[str, Any], case: Mapping[str, Any]) -> bool:
    return bool(body["outcome"] == case["outcome"] and body["code"] == case["code"])


def conformance(
    agreed: Record, *, hosted: Iterable[Record], native: Iterable[Record], machines: Iterable[Record],
    kernel: str, machine: str, environment: str, backend: str, created_at: str,
    contract: NumericContract | None = None, merged_revisions: frozenset[str] = frozenset(),
    releases: Mapping[str, str] | None = None, boards: Mapping[str, Mapping[str, str]] | None = None,
    acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """Go through a plan for one kernel, machine, environment and backend."""
    verify(agreed)
    if agreed["envelope"]["kind"] != "native.plan":
        raise ContractError("unknown_kind")
    _check_plan(agreed["payload"])
    if environment not in ("emulator", "physical"):
        raise ContractError("host_only_execution")
    fixed = agreed["payload"]
    cases = {item["case"]: item for item in fixed["cases"]}
    where: dict[str, Record] = {}
    for record in machines:
        verify(record)
        if record["envelope"]["kind"] != "machine.evidence":
            raise ContractError("unknown_kind")
        where[record["envelope"]["digest"]] = record
    excluded: dict[str, str] = {}
    sorted_runs: dict[str, dict[str, dict[str, Record]]] = {name: {"hosted": {}, "native": {}} for name in cases}
    used: dict[str, Record] = {}
    for role, records in (("hosted", hosted), ("native", native)):
        for record in records:
            verify(record)
            if record["envelope"]["kind"] != "native.run":
                raise ContractError("unknown_kind")
            body, name = record["payload"], record["envelope"]["digest"]
            used[name] = record
            reason = "host_only_execution" if body["role"] != role else _outside(body, fixed, cases)
            if reason is None and role == "native":
                ran = where.get(body["machine_evidence"])
                if ran is None:
                    reason = "run_not_supplied"
                elif ran["payload"]["kernel"] is None or ran["payload"]["kernel"]["built"] != kernel:
                    reason = "other_kernel"
                elif machine_name(ran["payload"]) != machine or body["environment"] != environment:
                    reason = "other_machine"
                elif body["backend"]["id"] != backend:
                    reason = "other_backend"
            if reason:
                excluded[name] = reason
            else:
                sorted_runs[body["fixture"]["id"]][role][name] = record

    rows = []
    for name, case in cases.items():
        ours, theirs = sorted_runs[name]["hosted"], sorted_runs[name]["native"]
        state, reasons = _judge(case, list(ours.values()), list(theirs.values()), fixed["repeats"])
        if state == "EQUAL":
            for ran in theirs.values():
                pair = compare(next(iter(ours.values())), ran, machine=where[ran["payload"]["machine_evidence"]],
                               created_at=created_at, contract=contract, merged_revisions=merged_revisions,
                               releases=releases, boards=boards, acceptance=acceptance)
                reasons |= set(pair["envelope"]["decision"]["reasons"]) - {"parity_accepted"}
                if pair["envelope"]["decision"]["outcome"] != "PASS":
                    state = "INCOMPLETE"
        rows.append({"case": name, "state": state, "reasons": sorted(reasons), "native_runs": len(theirs),
                     "evidence": sorted({*ours, *theirs})})
    states = {row["state"] for row in rows}
    failed = states & {"DIFFERENT", "UNSTABLE"}
    return _tool(
        "native.conformance", f"native:conformance:{kernel[7:]}:{machine}",
        {"schema_version": "1.0.0", "plan": agreed["envelope"]["digest"], "environment": environment,
         "kernel": kernel, "machine": machine, "backend": backend, "cases": rows,
         "excluded": [{"evidence": name, "reason": reason} for name, reason in sorted(excluded.items())]},
        created_at=created_at,
        inputs=[reference("plan", agreed), *(reference("run", used[name]) for name in sorted(used)),
                *(reference("machine", where[name]) for name in sorted(where))],
        outcome="FAIL" if failed else "PASS" if states == {"EQUAL"} else "NO_DECISION",
        reasons={f"has_{state.lower()}" for state in states},
        invalidated_by=["backend_changed", "kernel_changed", "machine_changed", "plan_changed", "upstream_changed"],
    )


def _judge(
    case: Mapping[str, Any], hosted: Sequence[Record], native: Sequence[Record], repeats: int,
) -> tuple[str, set[str]]:
    if any(not _expected(item["payload"], case) for item in hosted) \
            or len({_answer(item["payload"]) for item in hosted}) > 1:
        # The reference does not do what the plan says. Nothing can be compared with it.
        return "REFERENCE_WRONG", {"reference_disagrees"}
    bodies = [item["payload"] for item in native]
    outcomes = {body["outcome"] for body in bodies}
    if case["outcome"] in _NEGATIVE and outcomes & {"ACCEPTED", "COMPUTED"}:
        # One wrong yes is enough, whatever the other runs said and whether or not the reference ran.
        return "DIFFERENT", {"accepted_what_must_be_refused"}
    finished = [body for body in bodies if body["outcome"] not in ("ERROR", "RESOURCE_EXHAUSTED", "UNSUPPORTED")]
    if case["outcome"] == "REJECTED" and any(body["code"] != case["code"] for body in finished):
        return "DIFFERENT", {"wrong_error_code"}
    if case["outcome"] in ("ACCEPTED", "COMPUTED") and any(body["outcome"] == "REJECTED" for body in finished):
        return "DIFFERENT", {"refused_what_must_be_accepted"}
    if len({_answer(body) for body in finished}) > 1:
        return "UNSTABLE", {"runs_disagree"}
    if not native or not hosted:
        return "MISSING", {name for name, runs in (("no_native_run", native), ("no_hosted_run", hosted)) if not runs}
    if outcomes & {"ERROR", "RESOURCE_EXHAUSTED"}:
        return "UNFINISHED", {"run_did_not_finish"}
    if case["outcome"] != "UNSUPPORTED" and "UNSUPPORTED" in outcomes:
        return "UNSUPPORTED", {"native_operation_unsupported"}
    if _answer(bodies[0]) != _answer(hosted[0]["payload"]):
        return "DIFFERENT", {"results_differ"}
    # Two results from one boot are one observation.
    if len({body["machine_evidence"] for body in bodies}) < repeats:
        return "INCOMPLETE", {"too_few_runs"}
    return "EQUAL", set()
