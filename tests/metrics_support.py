"""Synthetic reports. The numbers are made up and measure nothing."""

from typing import Any

from fzkml_common import Ledger, Record
from observability import Metrics, run_key, summarize
from observability.collect import ATTEMPT, REVIEW
from observability.summary import STAGES, UNITS
from support import NOW, digest

SECRET = b"synthetic".ljust(32, b"-")
MISSING = {"value": None, "basis": "missing"}


def measured(value: int) -> dict[str, Any]:
    return {"value": value, "basis": "measured"}


def estimated(value: int) -> dict[str, Any]:
    return {"value": value, "basis": "estimated"}


def attempt(task: str = "one", number: int = 1, cost: Any = None, stages: Any = None, **changes: Any) -> dict[str, Any]:
    cells = {name: measured(10) for name in UNITS}
    cells["cost_microunits"] = cost or measured(100)
    return {
        "run": run_key(SECRET, task), "attempt": number, "task_class": "patch", "state": "COMPLETED",
        "stages": {**{name: measured(5) for name in STAGES}, **(stages or {})},
        "inference_calls": measured(1), "usage": cells, **changes,
    }


def serving(start: str = "warm", mark: str | None = "a", **cells: Any) -> dict[str, Any]:
    return {
        "configuration": digest(mark) if mark else None, "start": start, "accelerator_memory_bytes": measured(700),
        "load_milliseconds": measured(900 if start == "cold" else 0), "generation_milliseconds": measured(1000), **cells,
    }


def review(task: str = "one", mark: str = "a", decision: str | None = "d", **changes: Any) -> dict[str, Any]:
    return {
        "run": run_key(SECRET, task), "review": digest(mark), "seconds": measured(60),
        "cost_microunits": measured(40), "decision": digest(decision) if decision else None, **changes,
    }


class MetricsWorld:
    def __init__(self) -> None:
        self.ledger = Ledger()
        self.metrics = Metrics(self.ledger)
        self.planned: list[tuple[str, int]] = []
        self.due: list[tuple[str, str]] = []
        self.confirmed = {digest("d"), digest("e")}

    def close(self) -> None:
        self.ledger.close()

    def attempt(self, *args: Any, **changes: Any) -> bool:
        payload = attempt(*args, **changes)
        self.plan(payload["run"], payload["attempt"])
        return self.metrics.receive(ATTEMPT, payload, NOW)

    def plan(self, run: str, number: int) -> None:
        if (run, number) not in self.planned:
            self.planned.append((run, number))

    def review(self, *args: Any, **changes: Any) -> bool:
        payload = review(*args, **changes)
        self.due.append((payload["run"], payload["review"]))
        return self.metrics.receive(REVIEW, payload, NOW)

    def summary(self, name: str = "synthetic", **options: Any) -> Record:
        confirm = options.pop("confirm", lambda _, decision: decision in self.confirmed)
        return summarize(self.ledger, self.planned, due=self.due, lost=self.metrics.dropped, confirm=confirm, now=NOW, name=name, **options)
