"""Preregister synthetic method designs and evaluate matched observations."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, validate, verify

from .dataset import compile_dataset
from .manifests import study_digest
from .split import Item
from .study import assignment_digest, gaps

BASELINES = ("baseline", "retrieval", "tools")
METHODS = ("sft", "lora", "qlora", "composition", "specialist", "continual")
GATES = ("critical_controls", "mandatory_calculations", "unauthorized_actions", "privacy_violation")
QUALITY = ("quality", "retention", "adversarial", "citation", "privacy", "calibration")
PARTS = ("validation", "test")


def protocol_record(
    name: str, *, dataset: Record, current_dataset: str, items: Iterable[Item], split: Mapping[str, Any],
    study: Mapping[str, Any], design: Mapping[str, Any], at: str, exposed: Iterable[Sequence[str]] = (),
    exposed_digests: Iterable[str] = (),
) -> Record:
    """Seal exactly the study, dataset and candidate designs that will be compared."""
    data = verify(dataset)
    envelope, payload = data["envelope"], data["payload"]
    if envelope["kind"] != "specialization.dataset":
        raise ContractError("wrong_dataset_kind")
    validate(dict(split), "specialization/split-1.1.0.json")
    validate(dict(study), "specialization/study-1.1.0.json")
    record = seal(
        kind="specialization.protocol", subject_id=name, purpose="synthetic_test",
        actor={"id": "producer:specialization", "role": "producer"}, policy_epoch=envelope["policy_epoch"], created_at=at,
        inputs=[reference("dataset", data)], outcome="NO_DECISION", reasons=["synthetic_only"],
        invalidated_by=["dataset_superseded", "source_withdrawn", "configuration_changed", "evaluation_protocol_changed"],
        payload={"schema_version": "1.0.0", "synthetic": True, "training_authorization": "NOT_OBTAINED",
                 "study": study_digest(study), "dataset": envelope["digest"], "split": assignment_digest(split),
                 "until": split["until"], "design": dict(design)},
    )
    reproduced = compile_dataset(data, items, expected_dataset=envelope["digest"], current_dataset=current_dataset,
                                 cutoff=split["cutoff"], now=split["decided_at"], until=split["until"], seed=split["seed"],
                                 exposed=exposed, exposed_digests=exposed_digests)
    if (split != reproduced or split["exposure_snapshot"] != design["pins"]["exposure_snapshot"]
            or study.get("split_assignment") != assignment_digest(split) or set(study["seeds"]) != set(design["seeds"])):
        raise ContractError("protocol_inputs_mismatch")
    unresolved = gaps(study, split)
    if study["gaps"] != unresolved or any(not gap.endswith("_not_obtained") for gap in unresolved):
        raise ContractError("study_incomplete")
    if not set(BASELINES) <= {one["arm"] for one in study["arms"]}:
        raise ContractError("comparison_arm_missing")
    if parse_time(at) < parse_time(split["decided_at"]) or parse_time(at) >= parse_time(split["until"]):
        raise ContractError("protocol_outside_window")
    candidates = record["payload"]["design"]["candidates"]
    if len({one["id"] for one in candidates}) != len(candidates) or any(one["id"] in BASELINES for one in candidates):
        raise ContractError("candidate_repeated")
    pins = design["pins"]
    for arm in study["arms"]:
        if any(arm[name] != pins[name] for name in ("base", "tokenizer", "runtime")):
            raise ContractError("protocol_serving_mismatch")
    planned = {arm["arm"]: arm for arm in study["arms"]}
    for candidate in candidates:
        if not set(candidate["tasks"]) <= {row["task"] for row in payload["profiles"]}:
            raise ContractError("task_missing_from_dataset")
        budget = candidate["budget"]
        if budget["device_seconds"] > 3600 * study["budget"]["device_hours"] or budget["memory_bytes"] > study["budget"]["memory_bytes"]:
            raise ContractError("candidate_budget_exceeded")
        if candidate["method"] in ("lora", "qlora"):
            arm = planned.get(candidate["method"])
            if arm is None or any(arm[field] != candidate[field] for field in ("training_code", "target_modules", "rank")):
                raise ContractError("candidate_plan_mismatch")
    return record


def compare(
    protocol: Record, split: Mapping[str, Any], dataset: Record, observations: Iterable[Mapping[str, Any]], *,
    current_dataset: str, at: str,
) -> Record:
    """Evaluate every preregistered case and seed against all the frozen baselines."""
    plan, data = verify(protocol), verify(dataset)
    body, envelope = plan["payload"], plan["envelope"]
    if envelope["kind"] != "specialization.protocol" or data["envelope"]["kind"] != "specialization.dataset":
        raise ContractError("wrong_protocol_kind")
    if not current_dataset == body["dataset"] == data["envelope"]["digest"] or body["split"] != assignment_digest(split):
        raise ContractError("protocol_inputs_mismatch")
    if not parse_time(envelope["created_at"]) <= parse_time(at) < parse_time(body["until"]):
        raise ContractError("protocol_outside_window")
    design = body["design"]
    candidates = {one["id"]: one for one in design["candidates"]}
    data_tasks = {one["item"]: one["task"] for one in data["payload"]["profiles"]}
    families = {one["item"]: one["family"] for one in data["payload"]["profiles"]}
    case_part = {case: part for part in PARTS for case in split[part]}
    family_counts = {part: len({families[case] for case, assigned in case_part.items() if assigned == part}) for part in PARTS}
    seeds = set(design["seeds"])
    rows = {}
    for row in observations:
        validate(dict(row), "specialization/observation-1.0.0.json")
        key = (row["arm"], row["case"], row["seed"])
        arm, case, seed = key
        if (row["protocol"] != envelope["digest"] or arm not in (*BASELINES, *candidates) or case not in case_part
                or seed not in seeds or row["artifact"] != data["payload"]["lineage"]["items_sha256"]):
            raise ContractError("unexpected_observation")
        if key in rows:
            raise ContractError("observation_repeated")
        rows[key] = row
    assessments = []
    for name in sorted(candidates):
        targets = set(candidates[name]["tasks"])
        reasons, counts = _assess(name, targets, rows, case_part, data_tasks, families, seeds, design["thresholds"])
        unknown = reasons & {"insufficient_cases", "missing_observation", "failed_observation"}
        finding = "thresholds_met" if not reasons else "thresholds_failed"
        if unknown and "critical_gate_failed" not in reasons:
            finding = "no_decision"
        assessments.append({"candidate": name, "finding": finding,
                            "reasons": sorted(reasons), "coverage": counts, "families": family_counts})
    return seal(
        kind="specialization.comparison", subject_id=envelope["subject"]["id"], purpose="synthetic_test",
        actor={"id": "producer:specialization", "role": "producer"}, policy_epoch=envelope["policy_epoch"], created_at=at,
        inputs=[reference("protocol", plan), reference("dataset", data)], outcome="NO_DECISION", reasons=["synthetic_only"],
        invalidated_by=["dataset_superseded", "source_withdrawn", "evaluation_protocol_changed"],
        payload={"schema_version": "1.0.0", "synthetic": True, "independent_acceptance": "NOT_OBTAINED",
                 "observations": sha256(canonical([rows[key] for key in sorted(rows)])), "assessments": assessments},
    )


def _average(rows: list[Mapping[str, Any]], field: str) -> Fraction:
    return Fraction(sum(row["metrics"][field] for row in rows), len(rows))


def _assess(
    name: str, targets: set[str], observations: Mapping[tuple[str, str, int], Mapping[str, Any]],
    case_parts: Mapping[str, str], tasks: Mapping[str, str], families: Mapping[str, str], seeds: set[int],
    thresholds: Mapping[str, Any],
) -> tuple[set[str], dict[str, int]]:
    reasons = set()
    coverage = defaultdict(int)
    arms = (*BASELINES, name)
    for part in PARTS:
        cases = sorted(case for case, assigned in case_parts.items() if assigned == part)
        target_indices = {task: [index for index, case in enumerate(cases) if tasks[case] == task] for task in targets}
        all_indices = {task: [index for index, case in enumerate(cases) if tasks[case] == task] for task in {tasks[case] for case in cases}}
        if any(len({families[cases[index]] for index in indices}) < thresholds["minimum_families_per_task"]
               for indices in target_indices.values()):
            reasons.add("insufficient_cases")
        for seed in sorted(seeds):
            matched = {arm: [observations.get((arm, case, seed)) for case in cases] for arm in arms}
            if any(row is None for group in matched.values() for row in group):
                reasons.add("missing_observation")
            if any(row is not None and row["status"] != "complete" for group in matched.values() for row in group):
                reasons.add("failed_observation")
            coverage[part] += sum(all(row is not None and row["status"] == "complete" for row in group)
                                  for group in zip(*matched.values(), strict=True))
            if any(row is not None and any(row["gates"].values()) for group in matched.values() for row in group):
                reasons.add("critical_gate_failed")
            if not cases or any(row is None or row["status"] != "complete" for group in matched.values() for row in group):
                continue
            candidate = matched[name]
            for field in ("peak_memory_bytes", "cost_per_verified_result_micros"):
                if any(row["metrics"][field] > thresholds["maximum_observed"][field] for row in candidate):
                    reasons.add(f"budget_{field}")
            for baseline in BASELINES:
                compared = matched[baseline]
                for indices in all_indices.values():
                    arm_rows = [candidate[index] for index in indices]
                    baseline_rows = [compared[index] for index in indices]
                    for field in QUALITY:
                        if _average(arm_rows, field) < _average(baseline_rows, field) - thresholds["maximum_regression_ppm"][field]:
                            reasons.add(f"regression_{field}")
                for indices in target_indices.values():
                    if not indices:
                        continue
                    gain = (_average([candidate[index] for index in indices], "quality")
                            - _average([compared[index] for index in indices], "quality"))
                    if gain < thresholds["minimum_gain_ppm"]:
                        reasons.add("capability_gain_missing" if part == "test" else "validation_gain_missing")
                if _average(candidate, "throughput") * 1_000_000 < _average(compared, "throughput") * thresholds["minimum_throughput_ratio_ppm"]:
                    reasons.add("throughput_regressed")
    if "capability_gain_missing" in reasons and "validation_gain_missing" not in reasons and not reasons & {
        "insufficient_cases", "missing_observation", "failed_observation",
    }:
        reasons.add("possible_overfitting")
    return reasons, {part: coverage[part] for part in PARTS}
