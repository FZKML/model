"""Audit retained trial and cost-ledger evidence without changing the recorded replay."""

from fzkml_common import ContractError, Ledger, Record
from observability import Metrics, summarize
from observability.collect import ATTEMPT, REVIEW

from .replay import Replay, _METRIC_STATES
from .report import check_report

_DISPOSITIONS = {
    "COMPLETED": "successful", "FAILED": "failed", "REFUSED": "refused", "CANCELLED": "cancelled",
    "TIMED_OUT": "expired", "TOO_LATE": "late", "OVER_MEMORY": "limited", "OVER_BUDGET": "limited",
    "BUDGET_STOP": "limited",
}


def check_replay(done: Replay) -> None:
    """Reconcile attempt totals and the exact per-arm cost ledger summaries."""
    check_report(done.report, done.attempts)
    payload = done.report["payload"]
    linked = {row["digest"] for row in done.report["envelope"]["inputs"] if row["role"] == "summary"}
    if linked != {arm["summary"] for arm in payload["arms"]} or len(linked) != len(payload["arms"]):
        raise ContractError("summary_mismatch")
    arms = set(done.trials)
    for arm in payload["arms"]:
        name = arm["id"]
        summary = done.ledger.get(arm["summary"])
        if summary is None or summary["envelope"]["kind"] != "metrics.summary":
            raise ContractError("summary_missing")
        if summary["envelope"]["subject"]["id"] != f"metrics:summary:replay:{name}":
            raise ContractError("summary_mismatch")
        body = summary["payload"]
        cost, count, missing = body["cost"], body["counts"], body["missing"]
        trials = done.trials.get(name, {})
        outcomes = {status: sum(trial.state == status for trial in trials.values()) for status in arm["tasks"]}
        if (len(trials) != payload["planned_tasks"] or outcomes != arm["tasks"]
                or count["attempts"] != arm["attempts"]["total"] or count["accepted"] != 0
                or body["status"] != arm["cost_status"]
                or {"known": cost["attempts_microunits"], "missing": missing["cost_microunits"]}
                != {k: arm["cost_micros"][k] for k in ("known", "missing")}
                or arm["reviews"] != {
                    "count": count["reviews"], "unreviewed": outcomes["answered"] - count["reviews"],
                    "seconds": {"known": body["review_seconds"], "missing": missing["review_seconds"]},
                    "cost_micros": {"known": cost["reviews_microunits"], "missing": missing["review_cost_microunits"]},
                }):
            raise ContractError("cost_not_reconciled")
        arms.discard(name)
    if arms:
        raise ContractError("summary_mismatch")


def cost_breakdown(done: Replay, *, now: str) -> dict[str, Record]:
    """Build detailed synthetic summaries from the exact retained attempts and reviews."""
    check_replay(done)
    records, ledger = {}, Ledger()
    try:
        metrics = Metrics(ledger)
        reviews = done.ledger.history(REVIEW)
        for arm in done.report["payload"]["arms"]:
            name = arm["id"]
            planned = []
            for item in done.attempts:
                attempt = item["payload"]
                if attempt["arm"] != name:
                    continue
                run, number, state = attempt["run"], attempt["attempt"], attempt["state"]
                record = done.ledger.head(ATTEMPT, f"{run}/{number}")
                if record is None:
                    raise ContractError("attempt_metrics_missing")
                original = record["payload"]
                if (original["state"], original["stages"]["inference"]["value"],
                        original["usage"]["cost_microunits"]["value"]) != (
                    _METRIC_STATES[state], attempt["elapsed_ms"], attempt["cost_micros"]
                ):
                    raise ContractError("cost_not_reconciled")
                metrics.receive(ATTEMPT, _unversioned(original) | {"disposition": _DISPOSITIONS[state]}, now)
                planned.append((run, number))
            runs, due = {key for key, _ in planned}, []
            for review in reviews:
                original = review["payload"]
                if original["run"] in runs:
                    if original["decision"] is not None:
                        raise ContractError("unexpected_decision")
                    metrics.receive(REVIEW, _unversioned(original), now)
                    due.append((original["run"], original["review"]))
            summary = summarize(ledger, planned, due=due, lost=0, confirm=lambda *_: False,
                                now=now, name=f"reconciled:{name}")
            pinned = done.ledger.get(arm["summary"])
            assert pinned is not None  # check_replay verified this exact immutable record.
            fields = ("counts", "cost", "review_seconds", "status")
            if any(summary["payload"][field] != pinned["payload"][field] for field in fields):
                raise ContractError("cost_not_reconciled")
            records[name] = summary
        return records
    finally:
        ledger.close()


def _unversioned(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if key != "schema_version"}
