"""What a replayed trial would have asked of one host: memory, waiting, starts, tokens, reviews and cost.

Memory is calculated from a stated layout (#161). Times and tokens come from the script, so they are invented, and the queue
is simulated on top of them. Nothing here is measured, and nothing is ranked.
"""

import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256, verify
from observability import Job, Rules, plan_capacity, request_bytes, simulate
from observability.collect import SUMMARY
from routing import Trial

from .plan import PLAN
from .replay import Replay
from .report import REPORT, check_report

SERVICE = "trial_replay.service"


@dataclass(frozen=True)
class Load:
    """How the tasks arrive and how many run at once. One for the whole trial, so that no arm gets easier work."""

    sequences: int
    batch_tokens: int
    most_waiting: int
    gap_ms: int
    """The longest gap between two arrivals. The real gaps are drawn from the seed of the plan."""


def service(plan: Record, done: Replay, layouts: Mapping[str, Record], host: Record, load: Load, *, now: str) -> Record:
    """Account for one replay on one host. An arm whose layout is unknown stays unassessed and gets no queue."""
    verify(plan)
    check_report(done.report, done.attempts)
    rules, said = plan["payload"], done.report["payload"]
    if plan["envelope"]["kind"] != PLAN or said["plan"] != plan["envelope"]["digest"]:
        raise ContractError("plan_mismatch")
    wanted = {arm["id"]: arm for arm in rules["arms"]}
    if set(layouts) != set(wanted):
        raise ContractError("arm_missing" if set(wanted) - set(layouts) else "plan_mismatch")
    if min(load.sequences, load.batch_tokens) < 1 or min(load.most_waiting, load.gap_ms) < 0:
        raise ContractError("invalid_load")
    for name, stated in layouts.items():
        if stated["payload"]["build"] not in (None, wanted[name]["build"]):
            raise ContractError("layout_mismatch")
    rng, clock, arrivals = random.Random(f"arrivals:{rules['seed']}"), 0, []
    for _ in rules["tasks"]:
        clock += rng.randint(0, load.gap_ms)
        arrivals.append(clock)
    rows, inputs = [], [reference("report", done.report), reference("host", host)]
    for arm in said["arms"]:
        layout = layouts.get(arm["id"])
        summary = done.ledger.get(arm["summary"])
        if summary is None or summary["envelope"]["kind"] != SUMMARY:
            raise ContractError("summary_missing")
        if layout is None:
            capacity, queue, peak = _no_model()
        else:
            inputs.append(reference("layout", layout))
            capacity, queue, peak = _host(rules, done.trials[arm["id"]], layout, host, load, arrivals, now, plan["envelope"]["policy_epoch"])
        rows.append(_arm(arm, summary["payload"], capacity, queue, peak))
    return seal(
        kind=SERVICE, subject_id=done.report["envelope"]["subject"]["id"], purpose="evaluation",
        actor={"id": "evaluator:trial-replay", "role": "producer"}, policy_epoch=plan["envelope"]["policy_epoch"], created_at=now,
        inputs=inputs, outcome="NO_DECISION", reasons=["calculated_memory", "simulated_queue", "synthetic_replies"],
        invalidated_by=["host_changed", "layout_changed", "plan_changed"],
        payload={
            "schema_version": "1.0.0", "synthetic": True, "eligible_for_promotion": False, "measured": None,
            "report": done.report["envelope"]["digest"], "host": host["envelope"]["digest"],
            "load": {"arrivals": sha256(canonical(arrivals)), **vars(load)},
            "workload": sha256(canonical({"tasks": rules["tasks"], "prompts": rules["prompts"], "limits": rules["limits"], "caps": rules["caps"]})),
            "arms": rows, "ranking": None,
        },
    )


def _no_model() -> tuple[dict[str, Any], dict[str, Any], dict[str, int | None]]:
    """The rules arm loads nothing."""
    return _capacity("NOT_APPLICABLE"), _queue("NOT_APPLICABLE"), dict.fromkeys(("calculated_bytes", "reserved_bytes"))


def _capacity(status: str, **known: Any) -> dict[str, Any]:
    return {"status": status, "layout": None, "unknown": [], "fits": None, "limited_by": None, "short_bytes": None, "most_sequences": None, **known}


def _queue(status: str, **known: Any) -> dict[str, Any]:
    return {"status": status, "record": None, "started": None, "not_started": None, "delay_ms": None, **known}


def _host(
    rules: Mapping[str, Any], trials: Mapping[str, Trial], layout: Record, host: Record, load: Load, arrivals: list[int], now: str, epoch: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, int | None]]:
    context = rules["limits"]["context_tokens"]
    build = plan_capacity(
        host, [layout], now=now, policy_epoch=epoch, contexts=[context], sequences=[load.sequences], batches=[load.batch_tokens],
    )["payload"]["builds"][0]
    digest = layout["envelope"]["digest"]
    peak: dict[str, int | None] = dict.fromkeys(("calculated_bytes", "reserved_bytes"))
    if build["status"] != "ASSESSED":
        return _capacity("UNASSESSED", layout=digest, unknown=build["unknown"]), _queue("UNASSESSED"), peak
    row, body = build["combinations"][0], layout["payload"]
    main = "accelerator_bytes" if body["placement"] == "accelerator" else "ram_bytes"
    peak["calculated_bytes"] = row[main]
    capacity = _capacity(
        "ASSESSED", layout=digest, fits=row["feasible"], limited_by=row["limited_by"], short_bytes=row["short_bytes"],
        most_sequences=build["most_sequences"][0]["sequences"],
    )
    if not row["feasible"]:
        return capacity, _queue("DOES_NOT_FIT"), peak
    most, longest = rules["limits"]["max_output_tokens"], rules["caps"]["task_ms"]
    jobs = []
    for arrives, trial in zip(arrivals, (trials[task] for task in rules["tasks"]), strict=True):
        if not trial.elapsed_ms:
            continue  # It never reached a model, for example because the money had run out.
        # A prompt nobody counted could be as long as the context allows.
        prompt = trial.prompt_tokens if trial.prompt_tokens else context - most
        # The time includes every retry, and the rest of the limit where a time is unknown.
        jobs.append(Job(arrives, request_bytes(layout, prompt, most), trial.elapsed_ms, longest, longest + 1))
    # The arm fits with every sequence at its longest, so that much is there to give out.
    room = load.sequences * request_bytes(layout, context - most, most)
    record = simulate(jobs, Rules(room, load.sequences, load.most_waiting), now=now, policy_epoch=epoch)
    found = record["payload"]
    peak["reserved_bytes"] = found["peak"]["outstanding_bytes"]
    return capacity, _queue(
        "SIMULATED", record=record["envelope"]["digest"], started=found["started"], not_started=found["arrived"] - found["started"],
        delay_ms=found["queue_delay_ms"],
    ), peak


def _spread(found: Mapping[str, Any] | None) -> dict[str, Any]:
    return dict(found) if found else {"count": 0, "median": None, "p95": None}


def _arm(arm: Mapping[str, Any], said: Mapping[str, Any], capacity: dict[str, Any], queue: dict[str, Any], peak: dict[str, int | None]) -> dict[str, Any]:
    serving = said.get("serving") or {}
    latency, rate = serving.get("latency") or {}, serving.get("throughput")
    attempts, reviews, cost = arm["attempts"], arm["reviews"], arm["cost_micros"]
    spent = {"known": cost["known"], "missing": cost["missing"]}
    looked = reviews["cost_micros"]
    known = spent["known"] + looked["known"]
    whole = not (spent["missing"] or looked["missing"] or reviews["unreviewed"])
    return {
        "id": arm["id"], "capacity": capacity, "starts": serving.get("starts") or {"cold": 0, "warm": 0, "unknown": 0},
        "latency_ms": {kind: _spread(latency.get(kind)) for kind in ("cold", "warm")}, "load_ms": _spread(serving.get("load")),
        "output_tokens_per_1000_seconds": {"count": rate["count"], "value": rate["output_tokens_per_1000_seconds"]} if rate else None,
        "tokens": {"input": arm["input_tokens"], "output": arm["output_tokens"]},
        "peak": {
            **peak, "stated_bytes": arm["peak_bytes"]["highest_known"], "stated_accelerator_bytes": arm["accelerator_bytes"]["highest_known"],
            "missing": arm["peak_bytes"]["missing"],
        },
        "queue": queue,
        "failures": {
            "failed_attempts": attempts["total"] - attempts["states"]["COMPLETED"], "retries": attempts["retries"],
            "tasks_without_answer": sum(count for state, count in arm["tasks"].items() if state != "answered"),
        },
        "abstained": arm["practice"]["abstained"],
        "review": {
            "count": reviews["count"], "unreviewed": reviews["unreviewed"], "seconds": reviews["seconds"],
            "seconds_per_answer": -(-reviews["seconds"]["known"] // reviews["count"]) if reviews["count"] and not reviews["seconds"]["missing"] else None,
        },
        "cost_micros": {
            "attempts": spent, "reviews": looked, "charged": cost["charged"],
            # A share of an incomplete total would look exact and be wrong.
            "review_share_basis_points": looked["known"] * 10_000 // known if known and whole else None,
        },
        "cost_per_verified": arm["cost_per_accepted"],
    }
