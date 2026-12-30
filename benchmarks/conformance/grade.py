"""Compare a run with a suite. The five axes are graded apart and never summed."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, Record, parse_time, payload_digest, reference, seal, validate, verify

AXES = {
    "round": "arithmetic", "evaluate": "arithmetic",
    "encode": "serialization", "decode": "serialization", "public_inputs": "serialization",
    "verify": "proof_verification",
    **dict.fromkeys(("local_update", "decode_sum", "reconstruct", "release", "table", "largest_change"), "arithmetic"),
}
Payload = dict[str, Any]


def _check_suite(suite: Payload) -> None:
    version = suite.get("schema_version") if isinstance(suite, dict) else "1.0.0"
    if version not in ("1.0.0", "1.1.0"):
        raise ContractError("unknown_schema")
    validate(suite, f"conformance/suite-{version}.json")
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


def _assess(
    suite: Payload, run: Payload, states: dict[str, str], tallies: dict[str, dict[str, int]], own: set[str]
) -> list[Payload]:
    """Four questions kept apart. None of the answers is built from another."""
    artifacts = {item["id"]: item["digest"] for item in suite["suppliers"] if item["id"] not in own}
    given = [
        [(artifacts[item["supplier"]], item["outcome"]) for item in case["expected"]
         if item["supplier"] in artifacts]
        for case in suite["cases"]
    ]
    # Aliases of the same artifact supply one independent input. Unpinned
    # hand calculations collectively contribute one input of unknown provenance.
    several = sum(len({digest for digest, _ in answers}) > 1 for answers in given)
    if any(value != answers[0][1] for answers in given for _, value in answers):
        correct = "contradicted"
    elif not all(given):
        correct = "no_evidence"
    else:
        correct = "cross_checked" if several == len(given) else "single_source"
    name = f"{run['implementation']['id']} at {run['implementation']['revision']}"
    axes = "arithmetic", "serialization"
    used = [axis for axis in axes if tallies[axis]["cases"]]
    found = {states[axis] for axis in used}
    conform = next(
        (state for state in ("disagrees", "incomplete", "no_evidence") if state in found), "agrees_on_cases"
    )
    if not used:
        conform = "not_comparable"
    proof = states["proof_verification"]
    agreed = sum(tallies[axis]["agreed"] for axis in axes)
    return [
        {
            "question": "mathematical_correctness", "status": correct,
            "rests_on": f"{several} of {len(given)} expected answers have more than one supplier.",
            "not_shown": "That the contract asks for the right mathematics, or that an unlisted input is right.",
        },
        {
            "question": "implementation_conformance", "status": conform,
            "rests_on": f"{agreed} cases answered as expected by {name[:400]}.",
            "not_shown": "Any other implementation, build, configuration or input.",
        },
        {
            "question": "proof_validity", "status": "reported_elsewhere" if proof == "agrees" else proof,
            "rests_on": f"{tallies['proof_verification']['agreed']} receipts from a verifier that did not run here.",
            "not_shown": "That the setup was honest, the relation says what is meant, or the proof system is sound.",
        },
        {
            "question": "privacy_assurance", "status": "not_assessed",
            "rests_on": "Nothing in a conformance run speaks to it.",
            "not_shown": "Who sees which value, and whether noise is added and accounted for. See src/privacy.",
        },
    ]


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

    states = {axis: status(axis) for axis in tallies}
    return {
        "schema_version": "1.1.0", "suite": payload_digest(suite), "run": payload_digest(run),
        "axes": [{"axis": axis, "status": states[axis], **tally} for axis, tally in tallies.items()],
        "assessments": _assess(suite, run, states, tallies, own),
        "problems": [{"code": code, "case": case or None} for code, case in sorted(problems)],
    }


def seal_report(suite: Record, run: Record, *, actor: dict[str, str], created_at: str) -> Record:
    """FAIL on any disagreement, otherwise NO_DECISION. Agreement alone accepts nothing."""
    if (verify(suite)["envelope"]["kind"], verify(run)["envelope"]["kind"]) != ("conformance.suite", "conformance.run"):
        raise ContractError("wrong_kind")
    now = parse_time(created_at)
    if any(parse_time(item["envelope"]["created_at"]) > now for item in (suite, run)):
        raise ContractError("evidence_from_future")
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
