"""Aggregate matched evaluator observations into evidence for a capability decision."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify
from readiness import CRITERIA
from routing import components_digest
from scorecard import planning_protocol
from scorecard.score import LEVELS, PROTOCOL

from .binding import BINDING, COMMITMENT, RUN
from .compare import paired
from .observed import evaluate
from .planner import PRODUCTS, SOURCES, formal_proposal

DECISION = "evaluation_planning.decision"


@dataclass(frozen=True)
class ArmEvidence:
    """Observations supplied inside the trusted evaluator plane, with opaque task handles."""

    arm: str
    trial: str
    configuration: str
    budget: Mapping[str, int]
    results: Mapping[str, Mapping[str, str]]
    controls: Mapping[str, Mapping[str, bool | None]]


def _check(record: Record, kind: str, now: str, epoch: int) -> None:
    verify(record)
    envelope = record["envelope"]
    if envelope["kind"] != kind:
        raise ContractError("unknown_kind")
    if parse_time(envelope["created_at"]) > parse_time(now):
        raise ContractError("not_yet_valid")
    if envelope["policy_epoch"] != epoch:
        raise ContractError("stale_policy_epoch")


def _trial(
    binding: Record, protocol: Record, trial: Record, commitment: Record | None, run: Record | None, now: str,
) -> tuple[dict[str, Any], bool]:
    epoch = protocol["envelope"]["policy_epoch"]
    for record, kind in ((binding, BINDING), (protocol, PROTOCOL), (trial, "routing.plan")):
        _check(record, kind, now, epoch)
    fixed, rules = binding["payload"], trial["payload"]
    if (fixed["protocol"] != protocol["envelope"]["digest"]
            or rules["protocol"] != fixed["protocol"]
            or rules["confidence_percent"] != protocol["payload"]["confidence_percent"]
            or protocol["payload"] != planning_protocol()):
        raise ContractError("protocol_mismatch")
    if fixed["requirements"] != sha256(canonical(CRITERIA)):
        raise ContractError("requirements_changed")
    if fixed["trial_plan"] != trial["envelope"]["digest"]:
        raise ContractError("plan_mismatch")
    if commitment is not None:
        _check(commitment, COMMITMENT, now, epoch)
        if fixed["task_set"] != commitment["envelope"]["digest"]:
            raise ContractError("commitment_mismatch")
        if commitment["payload"]["tasks"] != len(rules["tasks"]):
            raise ContractError("task_count_differs")
    if run is not None:
        _check(run, RUN, now, epoch)
        if fixed["evaluator_run"] != run["envelope"]["digest"] or run["payload"]["commitment"] != fixed["task_set"]:
            raise ContractError("commitment_mismatch")
        if run["payload"]["protocol"] != fixed["protocol"]:
            raise ContractError("protocol_mismatch")
    return rules, commitment is not None and run is not None and not fixed["missing"]


def _observations(trial: Record, rules: dict[str, Any], arms: Mapping[str, dict[str, Any]],
                  evidence: ArmEvidence, metrics: set[str], controls: set[str]) -> None:
    if evidence.arm not in arms or (evidence.trial, evidence.configuration) != (
        trial["envelope"]["digest"], components_digest(arms[evidence.arm]),
    ):
        raise ContractError("plan_mismatch")
    if canonical(dict(evidence.budget)) != canonical(rules["budget"]):
        raise ContractError("budget_mismatch")
    tasks = set(rules["tasks"])
    if evidence.results.keys() != tasks or evidence.controls.keys() - tasks:
        raise ContractError("arms_not_matched")
    if any(row.keys() - metrics for row in evidence.results.values()):
        raise ContractError("metric_outside_capability")
    if any(row.keys() - controls or any(value is not None and type(value) is not bool for value in row.values())
           for row in evidence.controls.values()):
        raise ContractError("unknown_control")


def decide(
    binding: Record, protocol: Record, trial: Record, *, product: str, level: str, capability: str, source: str,
    families: Mapping[str, str], baseline: ArmEvidence, candidate: ArmEvidence, created_at: str,
    commitment: Record | None = None, run: Record | None = None,
) -> Record:
    """Audit the whole capability against the pinned baseline, without granting qualification."""
    declared = formal_proposal()["capability_metrics"]
    if product not in PRODUCTS or level not in LEVELS or capability not in declared or source not in SOURCES:
        raise ContractError("unknown_stratum")
    rules, bound = _trial(binding, protocol, trial, commitment, run, created_at)
    arms = {arm["id"]: arm for arm in rules["arms"]}
    if len(arms) != len(rules["arms"]) or baseline.arm != rules["baseline"] or baseline.arm == candidate.arm:
        raise ContractError("arms_not_matched")
    if len({canonical(arm["settings"]) for arm in arms.values()}) != 1:
        raise ContractError("arms_not_matched")
    tasks = rules["tasks"]
    if families.keys() != set(tasks) or any(type(value) is not str or not value.strip() for value in families.values()):
        raise ContractError("family_coverage_missing")
    metrics = set(declared[capability])
    mandatory = set(protocol["payload"]["mandatory"])
    for evidence in (baseline, candidate):
        _observations(trial, rules, arms, evidence, metrics, mandatory)
    mock = any(arms[evidence.arm]["mock"] for evidence in (baseline, candidate))
    source = "practice" if mock and source == "fresh" else source

    controls = {}
    for control in sorted(mandatory):
        observed = {evidence.controls.get(task, {}).get(control) for evidence in (baseline, candidate) for task in tasks}
        controls[control] = False if False in observed else None if None in observed else True

    rows = []
    for metric in sorted(metrics):
        before, after = (
            [(families[task], evidence.results[task].get(metric, "ungraded")) for task in tasks]
            for evidence in (baseline, candidate)
        )
        match = paired(before, after, candidates=(len(arms) - 1) * len(metrics),
                       confidence=rules["confidence_percent"])
        threshold = evaluate(product, level, capability, metric, source, after, controls=controls)
        rows.append({"metric": metric, "paired": match, "threshold_state": threshold["state"],
                     "candidate_families": threshold["families"], "interval_basis_points": threshold["success_interval_basis_points"]})
    reasons = _reasons(rows, controls, source, bound, rules["min_pairs"])
    failed = bool({"control_failed", "family_regression"} & reasons)
    state = "failed" if failed else "unassessed" if reasons else "statistical_gates_met"
    return seal(
        kind=DECISION, subject_id=binding["envelope"]["subject"]["id"], purpose="evidence",
        actor={"id": "evaluator:capability", "role": "producer"}, policy_epoch=protocol["envelope"]["policy_epoch"],
        created_at=created_at, inputs=[reference("binding", binding), reference("protocol", protocol), reference("trial", trial)],
        outcome="FAIL" if failed else "NO_DECISION", reasons=[*reasons, "acceptance_not_obtained"],
        invalidated_by=["plan_changed", "protocol_changed", "requirements_changed", "run_voided"],
        payload={"schema_version": "1.0.0", "binding": binding["envelope"]["digest"], "trial": trial["envelope"]["digest"],
                 "product": product, "level": level, "capability": capability, "source": source, "mock": mock,
                 "baseline_configuration": baseline.configuration, "candidate_configuration": candidate.configuration,
                 "metrics": rows, "controls": controls, "state": state, "grants": "nothing",
                 "independent_acceptance": "NOT_OBTAINED"},
    )


def _reasons(rows: list[dict[str, Any]], controls: Mapping[str, bool | None], source: str,
             bound: bool, minimum: int) -> set[str]:
    reasons = {row["threshold_state"] for row in rows if row["threshold_state"] != "statistical_threshold_met"}
    if not bound:
        reasons.add("binding_incomplete")
    if source != "fresh":
        reasons.add("non_evaluator_source")
    if False in controls.values():
        reasons.add("control_failed")
    if None in controls.values():
        reasons.add("control_missing")
    if any(row["paired"]["losses"] for row in rows):
        reasons.add("family_regression")
    if any(row["paired"]["open"] for row in rows):
        reasons.add("ungraded_families")
    if any(row["paired"]["families"] - row["paired"]["open"] < minimum for row in rows):
        reasons.add("underpowered")
    return reasons
