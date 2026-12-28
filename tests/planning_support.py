"""Invented evaluation plans. They hold counts, never a task."""

from typing import Any

from evaluation_planning import allocate, assess
from fzkml_common import Record, seal
from scorecard import planning_protocol
from scorecard import protocol as seal_protocol
from support import ACTOR, digest

EARLY, PLANNED, STARTED, BOUND = (f"2030-01-0{day}T00:00:00Z" for day in (1, 2, 3, 4))

CAPABILITY = "engineering_reasoning"


def cell(metric: str, families: int, **changes: Any) -> dict[str, Any]:
    return {"product": "core", "metric": metric, "capability": CAPABILITY, "source": "fresh",
            "families": families, "tasks": families, **changes}


def plan(level: str = "supervised", failures: int = 0, products: tuple[str, ...] = ("core", "os")) -> list[dict[str, Any]]:
    return [cell(metric, count, product=product) for product in products for metric, count in allocate(level, failures).items()]


def records(**changes: Any) -> dict[str, Record]:
    """Everything a plan can be bound to. All of it is invented."""
    def make(kind: str, name: str, payload: dict[str, Any], at: str) -> Record:
        return seal(kind=kind, subject_id=f"synthetic:{name}", payload=payload, purpose="evaluation", actor=ACTOR, policy_epoch=0,
                    created_at=at, outcome="NO_DECISION", reasons=["synthetic"])

    payload = assess(plan(), rules=changes.get("rules"))
    protocol = seal_protocol(changes.get("protocol", planning_protocol()), created_at=EARLY, policy_epoch=0)
    commitment = make("eval_request.commitment", "set", {
        "schema_version": "1.0.0", "set": "synthetic:set", "rotation": 1, "tasks": changes.get("tasks", payload["tasks"]["fresh"]),
        "root": digest("a"), "replaces": None,
    }, EARLY)
    run = make("eval_request.run", "run", {
        "schema_version": "1.0.0", "set": "synthetic:set", "commitment": changes.get("set_used", commitment["envelope"]["digest"]),
        "protocol": changes.get("protocol_used", protocol["envelope"]["digest"]),
        **{role: f"synthetic:{role}" for role in ("candidate", "runner", "scorer")},
    }, changes.get("started", STARTED))
    return {
        "assessment": make("evaluation_planning.assessment", "plan", payload, PLANNED), "protocol": protocol,
        "commitment": commitment, "run": run,
    }
