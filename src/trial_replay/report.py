"""Totals per arm, and the way back from a total to its attempts. Always synthetic, never a reason to promote."""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256, verify
from routing import Trial
from scorecard import percentile, practice, specialist

from .baseline import ABSTAIN
from .plan import practice_task

ATTEMPT = "trial_replay.attempt"
REPORT = "trial_replay.report"
STATES = (
    "COMPLETED", "FAILED", "REFUSED", "CANCELLED", "TIMED_OUT", "TOO_LATE", "OVER_MEMORY", "OVER_BUDGET", "BUDGET_STOP",
)
TRIALS = ("answered", "timed_out", "over_memory", "over_budget", "unavailable", "not_run")
RESULTS = ("correct", "incorrect", "abstained", "timed_out", "invalid")


def _total(values: Iterable[int | None]) -> dict[str, int]:
    """A sum of what is known, never without the number of values that are not."""
    found = list(values)
    return {"known": sum(value or 0 for value in found), "missing": found.count(None)}


def _peak(values: Iterable[int | None]) -> dict[str, int | None]:
    found = list(values)
    return {"highest_known": max((value for value in found if value is not None), default=None), "missing": found.count(None)}


def _spread(values: Iterable[int | None]) -> dict[str, int | None]:
    found = list(values)
    known = [value for value in found if value is not None]
    return {"count": len(known), "median": percentile(known, 50), "p95": percentile(known, 95), "missing": found.count(None)}


def totals(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Everything about one arm that follows from its attempts alone."""
    runs: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        runs.setdefault(row["run"], []).append(row)
    ran = [row for row in rows if row["ran"]]
    whole = []
    for found in runs.values():
        times = [row["elapsed_ms"] for row in found if row["ran"]]
        if times:
            whole.append(None if None in times else sum(times))
    states = Counter(row["state"] for row in rows)
    return {
        "attempts": {
            "total": len(rows), "calls": sum(row["calls"] for row in rows), "retries": len(rows) - len(runs),
            "states": {state: states[state] for state in STATES},
            "reasons": [{"code": code, "count": count} for code, count in sorted(Counter(row["reason"] for row in rows).items())],
        },
        "attempt_ms": _spread(row["elapsed_ms"] for row in ran), "task_ms": _spread(whole),
        "input_tokens": _total(row["input_tokens"] for row in rows),
        "output_tokens": _total(row["output_tokens"] for row in rows),
        "peak_bytes": _peak(row["peak_bytes"] for row in ran),
        "accelerator_bytes": _peak(row["accelerator_bytes"] for row in ran),
        "cost_micros": {**_total(row["cost_micros"] for row in rows), "charged": sum(row["charged_micros"] for row in rows)},
    }


def _root(attempts: Iterable[Record]) -> str:
    return sha256(canonical(sorted(item["envelope"]["digest"] for item in attempts)))


def _result(task: Any, output: str | None) -> str:
    reply = practice.Reply(output)
    if not task.id.startswith("specialist:"):
        return str(practice.grade(task, reply)["result"])
    if output == canonical(ABSTAIN).decode():  # How the rules arm says it. A specialist prompt asks for another form.
        return "abstained"
    # The gateway and the plan have already limited size and time.
    judged = specialist.grade(task, reply, max_bytes=1 << 20, max_ms=0)
    if judged["state"] not in ("answered", "abstained"):
        return "timed_out" if judged["state"] == "timed_out" else "invalid"
    if False not in [judged[name] for name in specialist.MEASURES]:
        return "correct"  # Also for an abstention that names what is missing.
    return "abstained" if judged["state"] == "abstained" else "incorrect"


def _practice(trials: Mapping[str, Trial]) -> dict[str, int]:
    """Whether the tooling can tell answers apart. These tasks and their answers are public, and made again here."""
    found: Counter[str] = Counter()
    for name, trial in trials.items():
        if trial.state in ("answered", "timed_out"):
            found[_result(practice_task(name), trial.output)] += 1
    return {**{result: found[result] for result in RESULTS}, "no_answer": len(trials) - sum(found.values())}


def build(
    record: Record, trial_plan: Record, attempts: Sequence[Record], trials: Mapping[str, Mapping[str, Trial]],
    summaries: Mapping[str, Record], *, now: str,
) -> Record:
    base, tasks = record["payload"]["baseline"]["id"], record["payload"]["tasks"]
    answered = {name: {task for task, trial in found.items() if trial.state == "answered"} for name, found in trials.items()}
    arms = []
    for name, summary in summaries.items():
        said, states = summary["payload"], Counter(trial.state for trial in trials[name].values())
        found = totals([item["payload"] for item in attempts if item["payload"]["arm"] == name])
        # Two ways to the same sums. The other one went through the ledger of #40.
        if (said["counts"]["attempts"], said["cost"]["attempts_microunits"], said["missing"]["cost_microunits"], said["counts"]["accepted"]) != (
            found["attempts"]["total"], found["cost_micros"]["known"], found["cost_micros"]["missing"], 0
        ):
            raise ContractError("cost_not_reconciled")
        arms.append({
            "id": name, "tasks": {state: states[state] for state in TRIALS}, **found,
            "reviews": {
                "count": said["counts"]["reviews"], "unreviewed": len(answered[name]) - said["counts"]["reviews"],
                "seconds": {"known": said["review_seconds"], "missing": said["missing"]["review_seconds"]},
                "cost_micros": {"known": said["cost"]["reviews_microunits"], "missing": said["missing"]["review_cost_microunits"]},
            },
            "cost_status": said["status"], "summary": summary["envelope"]["digest"],
            "cost_per_accepted": {"value": None, "withheld": "no_independent_decision"},
            "practice": _practice(trials[name]),
        })
    return seal(
        kind=REPORT, subject_id=record["envelope"]["subject"]["id"],
        payload={
            "schema_version": "1.0.0", "synthetic": True, "eligible_for_promotion": False,
            "plan": record["envelope"]["digest"], "routing_plan": trial_plan["envelope"]["digest"],
            "planned_tasks": len(tasks), "attempts": len(attempts), "attempts_root": _root(attempts), "arms": arms,
            "pairs": [
                {
                    "candidate": name, "both": len(answered[name] & answered[base]),
                    "candidate_only": len(answered[name] - answered[base]), "baseline_only": len(answered[base] - answered[name]),
                    "neither": len(tasks) - len(answered[name] | answered[base]), "finding": None, "withheld": "written_replies",
                }
                for name in summaries if name != base
            ],
            "independent_acceptance": "NOT_OBTAINED",
        },
        purpose="evaluation", actor={"id": "evaluator:trial-replay", "role": "producer"},
        policy_epoch=record["envelope"]["policy_epoch"], created_at=now,
        inputs=[reference("plan", record), *(reference("summary", item) for item in summaries.values())],
        outcome="NO_DECISION", reasons=["acceptance_not_obtained", "synthetic_replies"],
        invalidated_by=["component_changed", "plan_changed"],
    )


def check_report(report: Record, attempts: Sequence[Record]) -> None:
    """Add up the attempts again. Refuses a missing, extra or changed attempt, and a total that does not follow."""
    verify(report)
    if report["envelope"]["kind"] != REPORT:
        raise ContractError("unknown_kind")
    for item in attempts:
        verify(item)
        if item["envelope"]["kind"] != ATTEMPT:
            raise ContractError("unknown_kind")
    stated = report["payload"]
    if (stated["attempts"], stated["attempts_root"]) != (len(attempts), _root(attempts)):
        raise ContractError("attempts_incomplete")
    runs: dict[tuple[str, str], list[int]] = {}
    for item in attempts:
        row = item["payload"]
        name, number = row["run"], row["attempt"]
        if item["envelope"]["subject"]["id"] != f"trial_replay:{name}/{number}":
            raise ContractError("attempts_incomplete")
        runs.setdefault((row["arm"], name), []).append(number)
    if any(sorted(numbers) != list(range(1, len(numbers) + 1)) for numbers in runs.values()):
        raise ContractError("attempts_incomplete")
    if len({arm["id"] for arm in stated["arms"]}) != len(stated["arms"]):
        raise ContractError("totals_mismatch")
    for arm in stated["arms"]:
        found = totals([item["payload"] for item in attempts if item["payload"]["arm"] == arm["id"]])
        if any(arm[name] != value for name, value in found.items()):
            raise ContractError("totals_mismatch")
    if {item["payload"]["arm"] for item in attempts} - {arm["id"] for arm in stated["arms"]}:
        raise ContractError("totals_mismatch")


def drill_down(attempts: Sequence[Record], run: str) -> list[dict[str, Any]]:
    """Every attempt behind one opaque run id, in order."""
    found = sorted((item["payload"] for item in attempts if item["payload"]["run"] == run), key=lambda item: int(item["attempt"]))
    if not found:
        raise ContractError("unknown_attempt")
    return found
