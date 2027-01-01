"""Compare reruns under a protocol that was fixed beforehand."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any

from fzkml_common import (
    ContractError, Record, canonical, loads, parse_time, payload_digest, reference, seal, sha256, validate, verify,
)

from .manifest import differences, missing

Payload = dict[str, Any]
# A rerun with other code, inputs or seeds is another experiment, whatever a protocol says.
MAY_DIFFER = {"flags", "hardware", "image", "runtime", "target", "toolchain"}
KEEP = {"source", "locks", "toolchain", "image", "inputs", "outputs", "protocol"}
_WITHHELD = {"build_artifacts", "expected_outputs", "first_run_results"}


def check_protocol(protocol: Payload) -> list[str]:
    """Reject a malformed protocol. Return the reasons why a well-formed one cannot qualify."""
    validate(protocol, "environment/protocol-1.0.0.json")
    outputs = [item["name"] for item in protocol["outputs"]]
    slots = [item["slot"] for item in protocol["plan"]]
    if len(set(outputs)) != len(outputs) or len(set(slots)) != len(slots):
        raise ContractError("duplicate_id")
    registered, expires = parse_time(protocol["registered_at"]), parse_time(protocol["expires_at"])
    if expires <= registered:
        raise ContractError("invalid_expiry")
    for item in protocol["outputs"]:
        if (item["rule"] == "absolute_tolerance") != (item["tolerance"] is not None):
            raise ContractError("tolerance_mismatch", "a tolerance belongs to one rule only")
    exact = all(item["rule"] == "exact_bytes" for item in protocol["outputs"])
    if protocol["question"] == "byte_reproduction" and (protocol["allowed_differences"] or not exact):
        raise ContractError("question_mismatch", "byte reproduction allows no difference")
    if not set(protocol["allowed_differences"]) <= MAY_DIFFER:
        raise ContractError("question_mismatch", "that difference makes another experiment")

    found = set()
    approval = protocol["approval"]
    if approval is None:
        found.add("rule_not_approved")
    elif parse_time(approval["at"]) < registered:
        found.add("approval_precedes_protocol")
    operators = Counter(item["operator"] for item in protocol["plan"])
    if operators["first"] < 2 or operators["second"] < 1:
        found.add("plan_too_small")
    if set(protocol["withheld"]) != _WITHHELD:
        found.add("second_operator_not_blinded")
    if {item["role"] for item in protocol["preservation"]} != KEEP:
        found.add("preservation_incomplete")
    if any(parse_time(item["keep_until"]) < expires for item in protocol["preservation"]):
        found.add("preservation_ends_before_expiry")
    return sorted(found)


def _check_run(run: Payload, plan: dict[str, Payload]) -> None:
    newer = isinstance(run, dict) and run.get("schema_version") == "1.1.0"
    validate(run, f"environment/run-{'1.1.0' if newer else '1.0.0'}.json")
    if run["slot"] not in plan:
        raise ContractError("unknown_slot")
    if parse_time(run["finished_at"]) < parse_time(run["started_at"]):
        raise ContractError("invalid_interval")
    if (run["status"] == "completed") != (run["failure"] is None):
        raise ContractError("failure_mismatch")
    names = [item["name"] for item in run["outputs"]]
    if len(set(names)) != len(names):
        raise ContractError("duplicate_id")


def _output(rule: Payload, left: Payload | None, right: Payload | None) -> str:
    if left is None or right is None:
        return "missing"
    if left["digest"] == right["digest"]:
        # Equal bytes with unequal values means that one of the two records is wrong.
        return "equal_bytes" if left["values"] == right["values"] else "different"
    if rule["rule"] == "exact_bytes":
        return "different"
    one, two = left["values"], right["values"]
    if one is None or two is None:
        return "missing"
    if one == two:
        return "equal_values"
    limit = rule["tolerance"]
    if limit and len(one) == len(two) and all(
        abs(a - b) * limit["denominator"] <= limit["numerator"] for a, b in zip(one, two, strict=True)
    ):
        return "within_tolerance"
    return "different"


def _artifact_problems(
    outputs: Sequence[Payload], expected: Mapping[str, Any], run: str, artifacts: Mapping[tuple[str, str], bytes],
) -> set[str]:
    problems = set()
    if {output["name"] for output in outputs} != expected.keys():
        problems.add("output_inventory_mismatch")
    for output in outputs:
        content = artifacts.get((run, output["name"]))
        if content is None:
            problems.add("output_bytes_missing")
            continue
        if sha256(content) != output["digest"]:
            problems.add("output_bytes_changed")
            continue
        if output["values"] is not None:
            try:
                # When a v1.1 experiment cites numeric values the retained bytes must encode those values.
                if canonical(loads(content)) != canonical(output["values"]):
                    problems.add("output_values_differ")
            except ContractError:
                problems.add("output_values_differ")
    return problems


def compare(
    protocol: Payload, manifests: Sequence[Payload], runs: Sequence[Payload], *, at: str,
    artifacts: Mapping[tuple[str, str], bytes] | None = None,
) -> Payload:
    """The payload of an ``environment.delta``."""
    protocol_problems = check_protocol(protocol)
    problems: set[tuple[str, str]] = {(code, "") for code in protocol_problems}
    lacking = [(item, missing(item)) for item in manifests]
    known = {payload_digest(item): item for item, _ in lacking}
    gaps = {payload_digest(item): found for item, found in lacking}
    if protocol["manifest"] not in known:
        raise ContractError("unknown_manifest")
    plan = {item["slot"]: item for item in protocol["plan"]}
    approved = {(item["name"], item["version"], item["digest"]) for item in protocol["approved_dependencies"]}
    fixed = max(
        parse_time(moment)
        for moment in (protocol["registered_at"], *([protocol["approval"]["at"]] if protocol["approval"] else ()))
    )
    this = payload_digest(protocol)
    expected = {item["name"]: item["expected"] for item in protocol["outputs"]}

    seen: set[tuple[str, int]] = set()
    tally = {slot: Counter[str]() for slot in plan}
    usable: list[tuple[str, Payload]] = []
    for run in runs:
        _check_run(run, plan)
    first_operators = {run["operator"] for run in runs if plan[run["slot"]]["operator"] == "first"}
    for run in runs:
        key, slot = payload_digest(run), run["slot"]
        if (slot, run["attempt"]) in seen:
            raise ContractError("duplicate_attempt")
        seen.add((slot, run["attempt"]))
        manifest = known.get(run["manifest"])
        reasons = set()
        if manifest is None:
            reasons.add("manifest_missing")
        else:
            reasons |= set(gaps[run["manifest"]])
            for item in manifest["dependencies"]:
                for pin in (item["locked"], item["observed"]):
                    if pin and (item["name"], pin["version"], pin["digest"]) not in approved:
                        reasons.add("unapproved_dependency")
            if manifest.get("experiment") and run["status"] == "completed":
                reasons |= _artifact_problems(run["outputs"], expected, key, artifacts if artifacts is not None else {})
        if run["protocol"] != this:
            reasons.add("protocol_changed")
        if parse_time(run["started_at"]) <= fixed:
            reasons.add("rule_fixed_after_start")
        if parse_time(run["finished_at"]) > parse_time(at):
            reasons.add("run_in_the_future")
        if not run["clean_start"]:
            reasons.add("not_a_clean_start")
        if plan[slot]["operator"] == "first" and run["manifest"] != protocol["manifest"]:
            # Otherwise two runs could agree in an environment that nobody registered.
            reasons.add("not_the_registered_environment")
        if plan[slot]["operator"] == "second":
            if run["operator"] in first_operators:
                reasons.add("same_operator")
            if set(run["received"]) & set(protocol["withheld"]):
                reasons.add("second_operator_not_blinded")
        if run["attempt"] > plan[slot]["maximum_attempts"]:
            reasons.add("too_many_attempts")
        if protocol["approval"] and protocol["approval"]["approver"] == run["operator"]:
            reasons.add("operator_approved_own_rule")
        problems |= {(code, key) for code in reasons}
        if run["status"] != "completed":
            tally[slot][run["status"]] += 1
            problems.add(("run_not_completed", key))
        elif reasons:
            tally[slot]["excluded"] += 1
        else:
            tally[slot]["completed"] += 1
            usable.append((key, run))
    if len(first_operators) > 1:
        problems.add(("first_operator_not_one_person", ""))
    for slot in plan:
        attempts = {number for name, number in seen if name == slot}
        if not attempts:
            problems.add(("planned_run_missing", ""))
        elif attempts != set(range(1, max(attempts) + 1)):
            problems.add(("attempt_omitted", ""))
        elif not tally[slot]["completed"] and tally[slot]["excluded"] == 0:
            problems.add(("planned_run_never_completed", ""))
        if tally[slot]["completed"] > 1:
            problems.add(("repeated_after_success", ""))

    pairs, tested, bad = [], Counter[str](), set()
    allowed = set(protocol["allowed_differences"])
    for (left_key, left), (right_key, right) in combinations(sorted(usable, key=lambda item: item[1]["slot"]), 2):
        changed = differences(known[left["manifest"]], known[right["manifest"]])
        if not set(changed) <= allowed:
            problems.add(("new_comparison_needed", right_key))
            continue
        if changed:
            question = "cross_target"
        elif left["operator"] == right["operator"]:
            question = "repeatability"
        else:
            question = "second_operator"
        sides = [{item["name"]: item for item in run["outputs"]} for run in (left, right)]
        # Within one environment only equal bytes will do. A tolerance is for crossing targets.
        results = [
            {
                "name": rule["name"],
                "result": _output(
                    rule if changed else {**rule, "rule": "exact_bytes"},
                    sides[0].get(rule["name"]), sides[1].get(rule["name"]),
                ),
            }
            for rule in protocol["outputs"]
        ]
        tested[question] += 1
        if any(item["result"] in ("different", "missing") for item in results):
            bad.add(question)
        pairs.append({"left": left_key, "right": right_key, "question": question, "changed": changed, "outputs": results})
    for key, run in usable:
        got = {item["name"]: item["digest"] for item in run["outputs"]}
        # Expected bytes belong to the registered environment.
        if run["manifest"] == protocol["manifest"] and any(
            want is not None and got.get(name) != want for name, want in expected.items()
        ):
            problems.add(("expected_output_differs", key))
    expired = parse_time(at) >= parse_time(protocol["expires_at"])
    if expired:
        problems.add(("protocol_expired", ""))
    # Anything unexplained keeps a finding from being complete. A disclosed failure that a planned
    # retry made good is listed, but explained.
    codes = {code for code, _ in problems}
    whole = not codes - {"new_comparison_needed", "run_not_completed"}

    def status(question: str) -> str:
        if question in bad:
            return "disagrees"
        if expired:
            return "expired"
        if not tested[question]:
            return "not_comparable" if "new_comparison_needed" in codes else "no_evidence"
        return "agrees" if whole else "incomplete"

    questions = ("repeatability", "second_operator", "cross_target")
    return {
        "schema_version": "1.0.0",
        "protocol": this,
        "runs": sorted(payload_digest(run) for run in runs),
        "findings": [
            *({"question": name, "status": status(name), "pairs": tested[name]} for name in questions),
            {"question": "scientific_replication", "status": "not_assessed", "pairs": 0},
        ],
        "pairs": pairs,
        "attempts": [
            {
                "slot": slot,
                **{name: tally[slot][name] for name in ("completed", "failed", "aborted", "excluded")},
                "maximum": plan[slot]["maximum_attempts"],
            }
            for slot in plan
        ],
        "problems": [{"code": code, "run": run or None} for code, run in sorted(problems)],
    }


def seal_delta(
    protocol: Record,
    manifests: Sequence[Record],
    runs: Sequence[Record],
    *,
    actor: dict[str, str],
    created_at: str,
    artifacts: Mapping[tuple[str, str], bytes] | None = None,
) -> Record:
    """FAIL on any disagreement, otherwise NO_DECISION. The producer is not the second operator's judge."""
    wanted = [(protocol, "protocol"), *((m, "manifest") for m in manifests), *((r, "run") for r in runs)]
    if any(verify(record)["envelope"]["kind"] != f"environment.{kind}" for record, kind in wanted):
        raise ContractError("wrong_kind")
    payload = compare(
        protocol["payload"], [m["payload"] for m in manifests], [r["payload"] for r in runs], at=created_at,
        artifacts=artifacts,
    )
    findings = {item["question"]: item["status"] for item in payload["findings"]}
    failed = "disagrees" in findings.values() or any(
        item["code"] in ("expected_output_differs", "output_bytes_changed", "output_values_differ")
        for item in payload["problems"]
    )
    return seal(
        kind="environment.delta",
        subject_id=f"{protocol['envelope']['subject']['id']}#delta",
        payload=payload,
        purpose="evaluation",
        actor=actor,
        policy_epoch=protocol["envelope"]["policy_epoch"],
        created_at=created_at,
        inputs=[reference(f"{kind}_{number}", record) for number, (record, kind) in enumerate(wanted)],
        outcome="FAIL" if failed else "NO_DECISION",
        reasons=[f"{name}_{state}" for name, state in findings.items()],
        invalidated_by=["environment_changed", "input_changed", "protocol_changed", "protocol_expired"],
    )
