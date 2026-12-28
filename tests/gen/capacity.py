"""Capacity fixtures. Every host, build and time is invented."""

from capacity_support import RULES, UNKNOWN, arrivals, cell, host, layout, mixed, report, unified
from observability import simulate
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    assessed, queue = report(host(), layout(), layout(precision=None)), simulate(arrivals(200), RULES, now=T1, policy_epoch=0)

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    return {
        "valid/host.json": encode(host()),
        "valid/host-unified.json": encode(unified()),
        "valid/host-unknown.json": encode(host(accelerator_bytes=UNKNOWN)),
        "valid/layout.json": encode(layout()),
        "valid/layout-mixed.json": encode(mixed()),
        "valid/layout-unknown.json": encode(layout(cache=None)),
        "valid/capacity.json": encode(assessed),
        "valid/admission.json": encode(queue),
        "invalid/schema_violation--capacity-authorizes.json": broken(assessed, authorizes_run=True),
        "invalid/schema_violation--admission-lost.json": broken(queue, left_outstanding_bytes=1),
        "invalid/schema_violation--admission-speed.json": broken(queue, model_throughput=12),
        "invalid/schema_violation--layout-precision.json": broken(layout(), precision="tiny"),
        "invalid/schema_violation--host-negative.json": broken(host(), ram_bytes=cell(-1)),
    }
