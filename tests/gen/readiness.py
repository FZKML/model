"""Readiness fixtures. The qualified one describes an invented world, not any real system."""

from readiness import CRITERIA
from readiness_support import COMMITS, DOMAIN, ReadinessWorld, climbed
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    today, world = ReadinessWorld(CRITERIA), climbed(2)
    kinds = "readiness.claim", "readiness.event", "readiness.resolution", "readiness.rollback"
    blocked = today.readiness.status("os", "kernel", COMMITS, T1)
    event = world.happens(level=2, arms=["arm:synthetic"])
    frozen = world.readiness.status("core", DOMAIN, COMMITS, T1)
    world.settle(event)
    world.back_to(1)
    claim, stop, resolution, rollback = (world.store.records.history(kind)[0] for kind in kinds)
    today.close()
    world.close()
    granting, riskless, silent = copy(blocked), copy(claim), copy(stop)
    granting["payload"]["authority"] = "FULL"
    riskless["payload"]["residual_risks"] = []
    silent["payload"]["event"] = "minor_issue"
    files = {
        "valid/status-today.json": blocked,
        "valid/status-frozen.json": frozen,
        "valid/claim.json": claim,
        "valid/event.json": stop,
        "valid/resolution.json": resolution,
        "valid/rollback.json": rollback,
        "invalid/schema_violation--status-grants-authority.json": reseal(granting),
        "invalid/schema_violation--claim-without-risks.json": reseal(riskless),
        "invalid/schema_violation--unknown-event.json": reseal(silent),
    }
    return {name: encode(record) for name, record in files.items()}
