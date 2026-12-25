"""Compare a run with a suite. The five axes are graded apart and never summed."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, Record, parse_time, payload_digest, reference, seal, validate, verify

AXES = {
    "round": "arithmetic", "evaluate": "arithmetic",
    "encode": "serialization", "decode": "serialization", "public_inputs": "serialization",
    "verify": "proof_verification",
}
Payload = dict[str, Any]


def _check_suite(suite: Payload) -> None:
    validate(suite, "conformance/suite-1.0.0.json")
    suppliers = [item["id"] for item in suite["suppliers"]]
    cases = [item["id"] for item in suite["cases"]]
    if len(set(suppliers)) != len(suppliers) or len(set(cases)) != len(cases):
        raise ContractError("duplicate_id")
    for item in suite["suppliers"]:
        if item["kind"] != "hand_calculation" and item["digest"] is None:
            raise ContractError("unpinned_supplier")
    for case in suite["cases"]:
        named = [item["supplier"] for item in case["expected"]]
        if not set(named) <= set(suppliers) or len(set(named)) != len(named):
            raise ContractError("unknown_supplier")
        for item in case["expected"]:
            _check_outcome(item["outcome"])


def _check_outcome(outcome: Payload) -> None:
    if (outcome["state"] == "rejected") != (outcome["value"] == []):
        raise ContractError("malformed_outcome")


def _receipt(case: Payload, want: Payload, run: Payload, at: str) -> tuple[str, str | None]:
    """What a reported verification is worth for this case: a tally, and the reason."""
    found = [item for item in run["receipts"] if item["case"] == case["id"]]
    if not found:
        return "not_run", None
    receipt = found[0]
    current = (run["implementation"]["revision"], run["contract"]["digest"], run["relation"], run["key"])
    if (receipt["revision"], receipt["contract"], receipt["relation"], receipt["key"]) != current:
        return "excluded", "stale_receipt"
    if receipt["expires_at"] is not None and parse_time(receipt["expires_at"]) <= parse_time(at):
        return "excluded", "expired_receipt"
    if want["state"] == "rejected":
        return ("agreed", None) if receipt["result"] == "rejected" else ("disagreed", "accepted_invalid")
    if receipt["public_inputs"] != want["value"]:
        same = sorted(receipt["public_inputs"]) == sorted(want["value"])
        return "disagreed", "public_input_order" if same else "public_input_mismatch"
    return ("agreed", None) if receipt["result"] == "verified" else ("disagreed", "proof_rejected")


def grade(suite: Payload, run: Payload, *, at: str) -> Payload:
    """The payload of a ``conformance.report``."""
    _check_suite(suite)
    validate(run, "conformance/run-1.0.0.json")
    cases = {case["id"]: case for case in suite["cases"]}
    observed: dict[str, Payload | None] = {}
    for item in run["observations"]:
        if item["case"] in observed or item["case"] not in cases:
            raise ContractError("unknown_or_repeated_case")
        if cases[item["case"]]["operation"] == "verify":
            raise ContractError("receipt_required", "verification is reported by a receipt")
        if item["outcome"]:
            _check_outcome(item["outcome"])
        observed[item["case"]] = item["outcome"]
    names = [item["case"] for item in run["receipts"]]
    if len(set(names)) != len(names) or any(
        name not in cases or cases[name]["operation"] != "verify" for name in names
    ):
        raise ContractError("unknown_or_repeated_case")

    problems: set[tuple[str, str]] = set()
    comparable = True
    if run["contract"] != suite["contract"]:
        problems.add(("incompatible_contract", ""))
        comparable = False
    if run["suite"] != payload_digest(suite):
        problems.add(("stale_run", ""))
        comparable = False
    # An implementation may not mark its own work.
    own = {
        item["id"]
        for item in suite["suppliers"]
        if item["id"] == run["implementation"]["id"]
        or item["digest"] == run["implementation"]["digest"]
    }
    tallies = {
        axis: dict.fromkeys(("cases", "agreed", "disagreed", "not_run", "excluded"), 0)
        for axis in ("arithmetic", "serialization", "proof_verification", "protocol_security", "independent_review")
    }
    waived: dict[str, int] = dict.fromkeys(tallies, 0)
    for case in suite["cases"] if comparable else ():
        axis = AXES[case["operation"]]
        tally = tallies[axis]
        tally["cases"] += 1
        answers = [item["outcome"] for item in case["expected"] if item["supplier"] not in own]
        reason = None
        if not answers:
            result, reason = "excluded", "self_graded"
        elif any(item != answers[0] for item in answers):
            result, reason = "excluded", "suppliers_disagree"
        elif case["operation"] == "verify":
            result, reason = _receipt(case, answers[0], run, at)
        elif observed.get(case["id"]) is None:
            result = "not_run"
        else:
            result = "agreed" if observed[case["id"]] == answers[0] else "disagreed"
            reason = None if result == "agreed" else "wrong_answer"
        tally[result] += 1
        if result == "not_run" and not case["mandatory"]:
            waived[axis] += 1
        if reason:
            problems.add((reason, case["id"]))

    def status(axis: str) -> str:
        if axis == "protocol_security":
            return "not_assessed"
        if axis == "independent_review":
            return "not_obtained"
        tally = tallies[axis]
        if not comparable:
            return "not_comparable"
        if tally["disagreed"]:
            return "disagrees"
        if not tally["agreed"]:
            return "no_evidence"
        return "incomplete" if tally["excluded"] or tally["not_run"] > waived[axis] else "agrees"

    return {
        "schema_version": "1.0.0", "suite": payload_digest(suite), "run": payload_digest(run),
        "axes": [{"axis": axis, "status": status(axis), **tally} for axis, tally in tallies.items()],
        "problems": [{"code": code, "case": case or None} for code, case in sorted(problems)],
    }


def seal_report(suite: Record, run: Record, *, actor: dict[str, str], created_at: str) -> Record:
    """FAIL on any disagreement, otherwise NO_DECISION. Agreement alone accepts nothing."""
    if (verify(suite)["envelope"]["kind"], verify(run)["envelope"]["kind"]) != ("conformance.suite", "conformance.run"):
        raise ContractError("wrong_kind")
    payload = grade(suite["payload"], run["payload"], at=created_at)
    status = {item["axis"]: item["status"] for item in payload["axes"]}
    return seal(
        kind="conformance.report",
        subject_id=f"{run['envelope']['subject']['id']}#report",
        payload=payload,
        purpose="evaluation",
        actor=actor,
        policy_epoch=run["envelope"]["policy_epoch"],
        created_at=created_at,
        inputs=[reference("suite", suite), reference("run", run)],
        outcome="FAIL" if "disagrees" in status.values() else "NO_DECISION",
        reasons=[f"{axis}_{state}" for axis, state in status.items()],
        invalidated_by=["contract_changed", "implementation_changed", "input_changed", "suite_changed"],
    )
