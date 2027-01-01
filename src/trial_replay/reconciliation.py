"""Reconcile a synthetic replay against its retained metrics and budget ledger."""

from collections import Counter
from typing import Any

from fzkml_common import ContractError, Ledger, Record
from observability import summarize
from observability.collect import ATTEMPT, CONFLICT, RESERVATION, REVIEW, SUMMARY

from .plan import BASELINE
from .replay import Replay, _METRIC_STATES
from .report import TRIALS, check_report


def check_replay(done: Replay) -> None:
    """Rebuild each pinned cost summary in a scratch ledger and check every terminal charge."""
    check_report(done.report, done.attempts)
    payload = done.report["payload"]
    arms = {arm["id"]: arm for arm in payload["arms"]}
    pins = {row["digest"] for row in done.report["envelope"]["inputs"] if row["role"] == "summary"}
    if pins != {arm["summary"] for arm in arms.values()} or len(pins) != len(arms) or arms.keys() != done.trials.keys():
        raise ContractError("summary_mismatch")
    rows = {(item["payload"]["run"], item["payload"]["attempt"]): item["payload"] for item in done.attempts}
    history = done.ledger.history(ATTEMPT)
    metrics = {(item["payload"]["run"], item["payload"]["attempt"]): item for item in history}
    if len(rows) != len(done.attempts) or len(metrics) != len(history) or rows.keys() != metrics.keys():
        raise ContractError("attempts_incomplete")
    reservations = {
        (item["payload"]["run"], item["payload"]["attempt"]): item["payload"]
        for item in done.ledger.history(RESERVATION)
    }
    charged = {key for key, row in rows.items() if row["arm"] != BASELINE and row["state"] != "BUDGET_STOP"}
    if reservations.keys() != charged:
        raise ContractError("cost_not_reconciled")
    for key, row in rows.items():
        measured = metrics[key]["payload"]
        values = {"input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"],
                  "cost_microunits": row["cost_micros"], "peak_memory_bytes": row["peak_bytes"]}
        if (measured["state"] != _METRIC_STATES[row["state"]]
                or measured["stages"]["inference"]["value"] != row["elapsed_ms"]
                or measured["inference_calls"]["value"] != row["calls"]
                or any(measured["usage"][name]["value"] != value for name, value in values.items())):
            raise ContractError("cost_not_reconciled")
        if key in charged:
            held = reservations[key]
            expected = held["ceiling"] if row["cost_micros"] is None else row["cost_micros"]
            if (held["budget"], held["state"], held["charged"]) != (row["arm"], "SETTLED", expected):
                raise ContractError("cost_not_reconciled")
        else:
            expected = 0
        if row["charged_micros"] != expected:
            raise ContractError("cost_not_reconciled")
    if done.ledger.count(CONFLICT):
        raise ContractError("cost_not_reconciled")
    _summaries(done, arms, rows, metrics)


def _summaries(
    done: Replay, arms: dict[str, dict[str, Any]], rows: dict[tuple[str, int], dict[str, Any]],
    metrics: dict[tuple[str, int], Record],
) -> None:
    due = done.ledger.history(REVIEW)
    owners = {key[0]: row["arm"] for key, row in rows.items()}
    if any(item["payload"]["run"] not in owners or item["payload"]["decision"] is not None for item in due):
        raise ContractError("cost_not_reconciled")
    scratch = Ledger()
    try:
        for record in (*metrics.values(), *due):
            scratch.append(record)
        for name, arm in arms.items():
            summary = done.ledger.get(arm["summary"])
            if summary is None or summary["envelope"]["kind"] != SUMMARY:
                raise ContractError("summary_missing")
            planned = [key for key, row in rows.items() if row["arm"] == name]
            reviews = [(item["payload"]["run"], item["payload"]["review"]) for item in due if owners[item["payload"]["run"]] == name]
            rebuilt = summarize(scratch, planned, due=reviews, lost=0, confirm=lambda *_: False,
                                now=summary["envelope"]["created_at"], name=f"replay:{name}")
            if summary != rebuilt:
                raise ContractError("cost_not_reconciled")
            body = rebuilt["payload"]
            counts = Counter(item.state for item in done.trials[name].values())
            if (sum(counts.values()) != done.report["payload"]["planned_tasks"]
                    or arm["tasks"] != {state: counts[state] for state in TRIALS}
                    or arm["cost_status"] != body["status"] or arm["reviews"] != {
                        "count": len(reviews), "unreviewed": counts["answered"] - len(reviews),
                        "seconds": {"known": body["review_seconds"], "missing": body["missing"]["review_seconds"]},
                        "cost_micros": {"known": body["cost"]["reviews_microunits"],
                                        "missing": body["missing"]["review_cost_microunits"]},
                    }):
                raise ContractError("cost_not_reconciled")
    finally:
        scratch.close()
