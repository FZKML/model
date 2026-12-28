"""Tie a plan to the exact records it was made for, by digest only."""

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify
from readiness import CRITERIA
from scorecard.score import PROTOCOL

ASSESSMENT = "evaluation_planning.assessment"
BINDING = "evaluation_planning.binding"
COMMITMENT = "eval_request.commitment"
RUN = "eval_request.run"
TRIALS = ("routing.plan", "trial_replay.plan")


def bind(
    assessment: Record, protocol: Record, *, created_at: str, commitment: Record | None = None, run: Record | None = None,
    trial: Record | None = None,
) -> Record:
    """Say for which protocol, requirements, task set, evaluator run and trial plan an assessment was made.

    Whatever is missing is named. Nothing is copied from these records, so no name, task or answer can leak. A binding
    decides nothing: readiness (#43) does not accept any record of this module as evidence.
    """
    given = {"task_set": (commitment, (COMMITMENT,)), "evaluator_run": (run, (RUN,)), "trial_plan": (trial, TRIALS)}
    for record, kinds in ((assessment, (ASSESSMENT,)), (protocol, (PROTOCOL,)), *given.values()):
        if record is not None:
            verify(record)
            if record["envelope"]["kind"] not in kinds:
                raise ContractError("unknown_kind")
            if parse_time(record["envelope"]["created_at"]) > parse_time(created_at):
                raise ContractError("not_yet_valid")
    plan, rules = assessment["payload"], protocol["payload"]
    # The plan has to rest on the thresholds that count, and must not call another one decided.
    decided = {(rule["metric"], level, rule[level]) for rule in rules["thresholds"] for level in ("supervised", "independent")}
    if plan["confidence_percent"] != rules["confidence_percent"] or decided != {
        (row["metric"], row["level"], row["threshold"]) for row in plan["rows"] if row["threshold_status"] == "decided"
    } | {rule for rule in decided if rule[0] not in {row["metric"] for row in plan["rows"]}}:
        raise ContractError("protocol_mismatch")
    if commitment is not None and commitment["payload"]["tasks"] != plan["tasks"]["fresh"]:
        raise ContractError("task_count_differs")
    # A replay plan (#146) names no protocol, because written replies are never scored by one.
    if trial is not None and trial["payload"].get("protocol", protocol["envelope"]["digest"]) != protocol["envelope"]["digest"]:
        raise ContractError("protocol_mismatch")
    if run is not None:
        if commitment is None or run["payload"]["commitment"] != commitment["envelope"]["digest"]:
            raise ContractError("commitment_mismatch")
        if run["payload"]["protocol"] != protocol["envelope"]["digest"]:
            raise ContractError("protocol_mismatch")
        # A number chosen after the run began can be chosen to fit it.
        if parse_time(assessment["envelope"]["created_at"]) >= parse_time(run["envelope"]["created_at"]):
            raise ContractError("planned_after_the_run")
    found = {name: record for name, (record, _) in given.items() if record is not None}
    missing = sorted(set(given) - set(found))
    waiting = sorted({row["metric"] for row in plan["rows"] if row["threshold_status"] != "decided"})
    return seal(
        kind=BINDING, subject_id=assessment["envelope"]["subject"]["id"],
        payload={
            "schema_version": "1.0.0", "assessment": assessment["envelope"]["digest"], "protocol": protocol["envelope"]["digest"],
            "requirements": sha256(canonical(CRITERIA)),
            **{name: found[name]["envelope"]["digest"] if name in found else None for name in given},
            "missing": missing, "thresholds_not_accepted": waiting, "grants": "nothing",
        },
        purpose="evidence", actor=assessment["envelope"]["actor"], policy_epoch=protocol["envelope"]["policy_epoch"],
        created_at=created_at,
        inputs=[reference("assessment", assessment), reference("protocol", protocol), *(reference(name, found[name]) for name in sorted(found))],
        outcome="NO_DECISION",
        reasons=[*(f"{name}_missing" for name in missing), *(["thresholds_not_accepted"] if waiting else []), "planning_only"],
        invalidated_by=["plan_changed", "protocol_changed", "requirements_changed"],
    )
