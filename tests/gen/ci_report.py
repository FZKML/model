"""A synthetic report over a retried run (#26)."""

from support import copy, encode, reseal

from .ci_event import CPU
from .ci_receipt import AFTER, World

import ci_collector.report as reports  # isort: skip  # gen.ci_event makes adapters importable.


def retried() -> World:
    world = World(CPU)
    world.attempts.clear()
    world.attempt("failure", proof="failure", **{"required-cpu": "failure"})
    world.attempt()
    return world


def build() -> dict[str, bytes]:
    _, found = reports.save(retried(), "FZKML/fzkml", [101], at=AFTER)
    hidden = copy(found)
    hidden["payload"]["runs"][0]["earlier_failures_ignored"] = True
    return {"valid/retried.json": encode(found), "invalid/unknown_field--ignored-failures.json": encode(reseal(hidden))}
