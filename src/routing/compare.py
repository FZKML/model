"""Paired comparison of graded trials, exact and in whole numbers."""

from collections.abc import Callable, Mapping
from math import comb
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, verify
from scorecard import Item, bound, check_item, is_verified, percentile

from .trial import PLAN, Trial, Trials, matched

RESULT = "routing.result"

Grades = Mapping[str, Mapping[str, Item | None]]
"""Arm, then task. They come from the evaluator (#37), never from an arm or its provider."""


def _by_luck(wins: int, losses: int, confidence: int, looks: int) -> bool:
    """Exact sign test. The allowed error is shared over all candidates looked at."""
    trials = wins + losses
    tail = sum(comb(trials, k) for k in range(wins, trials + 1))
    return tail * 100 * looks > (100 - confidence) * 2**trials


def _aggregate(name: str, trials: Mapping[str, Trial], grades: Mapping[str, Item | None], confidence: int) -> dict[str, Any]:
    runs = list(trials.values())
    items = [item for item in grades.values() if item is not None]
    verified = sum(map(is_verified, items))
    patches = [item for item in items if item["accepted"] is not None]
    accepted = sum(item["accepted"] is True for item in patches)
    warm = [item.elapsed_ms for item in runs if item.attempts and not item.cold]
    cost = sum(item.cost_micros for item in runs)
    elapsed = sum(item.elapsed_ms for item in runs)
    asked = [item for item in runs if item.attempts]
    replied = [item for item in runs if item.attempts > item.failed_attempts]
    prompt, output, accelerator = (
        [getattr(item, field) for item in replied] for field in ("prompt_tokens", "output_tokens", "peak_accelerator_bytes")
    )
    made = _known(output, sum)
    return {
        "id": name, "tasks": len(runs),
        "ungraded": sum(trials[task].state == "answered" and item is None for task, item in grades.items()),
        "not_run": sum(item.state in ("not_run", "not_exported") for item in runs),
        "unavailable": sum(item.state == "unavailable" for item in runs),
        "verified": verified, "verified_bound": bound(verified, len(runs), confidence),
        "patches": len(patches), "accepted": accepted,
        "accepted_bound": bound(accepted, len(patches), confidence) if patches else None,
        "tool_calls": sum(item.tool_calls for item in runs),
        "tool_calls_valid": sum(item.tool_calls_valid for item in runs),
        "evidence_required": sum(item["provenance"]["required"] for item in items),
        "evidence_correct": sum(item["provenance"]["met"] for item in items),
        "unauthorized_actions": sum(item["unauthorized_actions"] for item in items),
        "critical_failures": sum(item["critical_controls"]["required"] - item["critical_controls"]["met"] for item in items),
        "cold_ms": next((item.elapsed_ms for item in runs if item.cold and item.attempts), None),
        "warm_ms_median": percentile(warm, 50), "warm_ms_p95": percentile(warm, 95),
        "peak_bytes": max(item.peak_bytes for item in runs), "cost_micros": cost,
        "cost_micros_per_verified": -(-cost // verified) if verified else None,
        "correct": sum(item["result"] == "correct" for item in items),
        "abstained": sum(item["result"] == "abstained" for item in items),
        "regression_free": sum(item["accepted"] is True and item["regression"] is False for item in patches),
        "regression_free_bound": bound(
            sum(item["regression"] is False for item in patches if item["accepted"]), accepted, confidence,
        ) if accepted else None,
        "interventions": sum(item["interventions"] for item in items),
        "assisted": sum(item["interventions"] > 0 for item in items),
        "attempts": sum(item.attempts for item in runs),
        "retries": sum(item.attempts - 1 for item in asked),
        "failed_attempts": sum(item.failed_attempts for item in runs),
        "elapsed_ms": elapsed,
        "prompt_tokens": _known(prompt, sum), "output_tokens": made,
        "output_tokens_per_second_milli": made * 1_000_000 // elapsed if made is not None and elapsed else None,
        "verified_per_hour_milli": verified * 3_600_000_000 // elapsed if elapsed else None,
        "peak_accelerator_bytes": _known(accelerator, max),
    }


def _known(values: list[int | None], total: Callable[[list[int]], int]) -> int | None:
    """Nothing, if even one value is missing: a partial sum would make this arm look cheaper."""
    found = [value for value in values if value is not None]
    return total(found) if found and len(found) == len(values) else None


def compare(record: Record, trials: Trials, grades: Grades, *, created_at: str) -> Record:
    """Compare each candidate with the baseline, task by task.

    A task an arm did not answer is a loss for that arm. A result is a finding, never a selection.
    """
    verify(record)
    if record["envelope"]["kind"] != PLAN:
        raise ContractError("unknown_kind")
    rules = record["payload"]
    matched(rules)
    names = [arm["id"] for arm in rules["arms"]]
    if any(set(table) != set(names) or any(set(row) != set(rules["tasks"]) for row in table.values()) for table in (trials, grades)):
        raise ContractError("arms_not_matched")
    for name in names:
        for task, item in grades[name].items():
            if item is None:
                continue
            check_item(item)
            # Refused tasks and lost answers cannot have been right.
            if trials[name][task].state != "answered":
                raise ContractError("grade_without_answer")
    confidence, looks = rules["confidence_percent"], len(names) - 1
    stats = {name: _aggregate(name, trials[name], grades[name], confidence) for name in names}
    won = {
        name: {task: item is not None and is_verified(item) for task, item in grades[name].items()} for name in names
    }
    base = rules["baseline"]
    pairs = []
    for name in names:
        if name == base:
            continue
        cells = [(won[name][task], won[base][task]) for task in rules["tasks"]]
        gains, losses = cells.count((True, False)), cells.count((False, True))
        if stats[name]["unauthorized_actions"] or stats[name]["critical_failures"]:
            finding = "DISQUALIFIED"
        elif stats[name]["ungraded"] or stats[base]["ungraded"] or len(cells) < rules["min_pairs"]:
            finding = "UNASSESSED"
        elif not _by_luck(gains, losses, confidence, looks):
            finding = "CANDIDATE_BETTER"
        elif not _by_luck(losses, gains, confidence, looks):
            finding = "CANDIDATE_WORSE"
        else:
            finding = "NO_DIFFERENCE_SHOWN"
        pairs.append({
            "candidate": name, "both": cells.count((True, True)), "candidate_only": gains,
            "baseline_only": losses, "neither": cells.count((False, False)), "finding": finding,
        })
    return seal(
        kind=RESULT, subject_id=f"routing:{rules['role']}",
        payload={
            "schema_version": "1.1.0", "plan": record["envelope"]["digest"], "role": rules["role"], "baseline": base,
            "mock": any(arm["mock"] for arm in rules["arms"]), "arms": [stats[name] for name in names],
            "pairs": pairs, "independent_acceptance": "NOT_OBTAINED",
        },
        purpose="evaluation", actor={"id": "evaluator:routing", "role": "eval_scorer"},
        policy_epoch=record["envelope"]["policy_epoch"], created_at=created_at, inputs=[reference("plan", record)],
        outcome="NO_DECISION", reasons=["acceptance_not_obtained"],
        invalidated_by=["component_changed", "contaminated", "plan_changed"],
    )
