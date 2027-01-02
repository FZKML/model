"""Arrival-relative companion evidence for the pinned legacy trial service."""

import random
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256
from observability import request_bytes, run_key

from .deadlines import Attempt, Limits, Request, Schedule, simulate_deadlines
from .replay import Replay
from .service import Load, service

DEADLINES = "trial_replay.deadlines"


def deadline_service(
    plan: Record, done: Replay, layouts: Mapping[str, Record], host: Record, load: Load, *, now: str,
    run_secret: bytes, schedule: Schedule = Schedule(), queue_timeout_ms: int | None = None, lease_ms: int | None = None,
) -> Record:
    """Replay retained script durations under one arrival-relative budget. Report estimates only."""
    legacy = service(plan, done, layouts, host, load, now=now)
    rules, said = plan["payload"], legacy["payload"]
    generator, clock, arrivals = random.Random(f"arrivals:{rules['seed']}"), 0, []
    for _ in rules["tasks"]:
        clock += generator.randint(0, load.gap_ms)
        arrivals.append(clock)
    if sha256(canonical(arrivals)) != said["load"]["arrivals"]:
        raise ContractError("arrivals_mismatch")
    epoch = plan["envelope"]["policy_epoch"]
    cap, context, output = rules["caps"]["task_ms"], rules["limits"]["context_tokens"], rules["limits"]["max_output_tokens"]
    wait, lease = cap if queue_timeout_ms is None else queue_timeout_ms, cap if lease_ms is None else lease_ms
    empty = simulate_deadlines((), Limits(0, load.sequences, load.most_waiting, load.batch_tokens), schedule).payload
    if any(type(n) is not int or n < 0 for n in (wait, lease)):
        raise ContractError("invalid_schedule")
    attempts: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in done.attempts:
        row = record["payload"]
        attempts[row["arm"], row["run"]].append(row)
    rows = []
    for arm in said["arms"]:
        name, capacity, result = arm["id"], arm["capacity"], None
        if capacity["fits"]:
            result = _deadline_arm(name, done, attempts, rules["tasks"], arrivals, layouts[name], load,
                                   (context, output, cap, wait, lease), schedule, run_secret)
        rows.append({"id": name, "layout": capacity["layout"], "status": capacity["status"],
                     "fits": capacity["fits"], "unknown": capacity["unknown"], "simulation": result})
    body = {
        "schema_version": "1.0.0", "synthetic": True, "eligible_for_promotion": False, "measured": None,
        "plan": plan["envelope"]["digest"], "report": done.report["envelope"]["digest"], "host": host["envelope"]["digest"],
        "arrivals": sha256(canonical(arrivals)), "limits": {**vars(load), "deadline_ms": cap, "wait_ms": wait, "lease_ms": lease},
        "schedule": empty["schedule"], "arms": rows,
    }
    return seal(kind=DEADLINES, subject_id=done.report["envelope"]["subject"]["id"], purpose="evaluation",
                actor={"id": "evaluator:trial-replay", "role": "producer"}, policy_epoch=epoch, created_at=now,
                inputs=[reference("plan", plan), reference("report", done.report), reference("host", host), reference("legacy_service", legacy),
                        *(reference("layout", layouts[name]) for name in sorted(layouts))],
                outcome="NO_DECISION", reasons=["simulated_deadlines", "synthetic_replies"],
                invalidated_by=["host_changed", "layout_changed", "plan_changed"], payload=body)


def _deadline_arm(
    name: str, done: Replay, attempts: Mapping[tuple[str, str], list[dict[str, Any]]], tasks: list[str], arrivals: list[int],
    layout: Record, load: Load, budgets: tuple[int, int, int, int, int], schedule: Schedule, run_secret: bytes,
) -> dict[str, Any]:
    context, output, cap, wait, lease = budgets
    runs = {task: run_key(run_secret, f"{name}/{task}") for task in tasks}
    assigned = {run for (arm, run) in attempts if arm == name}
    if assigned - set(runs.values()):
        raise ContractError("attempts_incomplete")
    room = load.sequences * request_bytes(layout, context - output, output)
    jobs = []
    for task, arrives in zip(tasks, arrivals, strict=True):
        rows = sorted(attempts.get((name, runs[task]), ()), key=lambda row: row["attempt"])
        if [row["attempt"] for row in rows] != list(range(1, done.trials[name][task].attempts + 1)):
            raise ContractError("attempts_incomplete")
        ran = [row for row in rows if row["ran"]]
        prompt = max((row["input_tokens"] or context - output for row in ran), default=context - output)
        amount = request_bytes(layout, prompt, output) if prompt + output <= context else room + 1
        steps = tuple(Attempt(row["elapsed_ms"], row["state"] in ("COMPLETED", "TOO_LATE")) for row in ran)
        jobs.append(Request(arrives, amount, cap, wait, lease, steps))
    return simulate_deadlines(jobs, Limits(room, load.sequences, load.most_waiting, load.batch_tokens), schedule).payload
