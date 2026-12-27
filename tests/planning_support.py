"""Invented evaluation plans. They hold counts, never a task."""

from typing import Any

from evaluation_planning import allocate

CAPABILITY = "engineering_reasoning"


def cell(metric: str, families: int, **changes: Any) -> dict[str, Any]:
    return {"product": "core", "metric": metric, "capability": CAPABILITY, "source": "fresh",
            "families": families, "tasks": families, **changes}


def plan(level: str = "supervised", failures: int = 0, products: tuple[str, ...] = ("core", "os")) -> list[dict[str, Any]]:
    return [cell(metric, count, product=product) for product in products for metric, count in allocate(level, failures).items()]
