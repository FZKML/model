"""Readiness fixtures. The qualified one describes an invented world, not any real system."""

from fzkml_common import Record
from readiness import CRITERIA, verdict_scope
from readiness_support import COMMITS, DOMAIN, PLATFORM, RAW, ReadinessWorld, climbed, observation
from support import copy, encode, reseal
from trust_support import T1


def first(record: Record) -> Record:
    """The same payload as version 1.0.0 had it, without the platform and the criteria. Old records stay readable."""
    old = copy(record)
    old["payload"]["schema_version"] = "1.0.0"
    del old["payload"]["platform"]
    old["payload"].pop("criteria", None)
    return reseal(old)


def build() -> dict[str, bytes]:
    today, world = ReadinessWorld(CRITERIA), climbed(2)
    kinds = "readiness.claim", "readiness.event", "readiness.resolution", "readiness.rollback"
    blocked = today.readiness.status("os", "kernel", COMMITS, T1, PLATFORM)
    event = world.happens(level=2, arms=["arm:synthetic"])
    frozen = world.readiness.status("core", DOMAIN, COMMITS, T1, PLATFORM)
    world.settle(event)
    world.back_to(1)
    claim, stop, resolution, rollback = (world.store.records.history(kind)[0] for kind in kinds)
    today.close()
    world.close()
    granting, riskless, silent = copy(blocked), copy(claim), copy(stop)
    # Honest about itself, so it can qualify nothing.
    seen = observation(verdict_scope("core", DOMAIN, "worker_isolation"), COMMITS["model"], [RAW], {"basis": "synthetic"})
    vague, unsourced, half = copy(seen), copy(seen), copy(claim)
    vague["payload"]["basis"] = "mostly_real"
    unsourced["payload"]["sources"] = []
    del half["payload"]["platform"]["hardware"]
    granting["payload"]["authority"] = "FULL"
    riskless["payload"]["residual_risks"] = []
    silent["payload"]["event"] = "minor_issue"
    files = {
        "valid/status-today.json": blocked,
        "valid/status-frozen.json": frozen,
        "valid/claim.json": claim,
        "valid/claim-without-platform.json": first(claim),
        "valid/status-without-platform.json": first(blocked),
        "valid/observation-synthetic.json": seen,
        "valid/event.json": stop,
        "valid/resolution.json": resolution,
        "valid/rollback.json": rollback,
        "invalid/schema_violation--status-grants-authority.json": reseal(granting),
        "invalid/schema_violation--claim-without-risks.json": reseal(riskless),
        "invalid/schema_violation--unknown-event.json": reseal(silent),
        "invalid/schema_violation--unknown-basis.json": reseal(vague),
        "invalid/schema_violation--observation-without-sources.json": reseal(unsourced),
        "invalid/schema_violation--claim-on-half-a-platform.json": reseal(half),
    }
    return {name: encode(record) for name, record in files.items()}
