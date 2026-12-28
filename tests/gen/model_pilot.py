"""Pilot fixtures. Every model, host and answer is invented."""

from fzkml_common import ContractError
from model_manifest import Material, preflight
from pilot_support import PilotWorld
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    world = PilotWorld()
    ready, empty = world.look(), preflight(world.plan, Material(), world.verifier, T1)
    denied = world.look(review=world.reviewed(outcome="FAIL"))
    failed = world.go(world.recorded(coding=ContractError("out_of_memory"))).record

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    permission = world.material.permission["record"]
    found = {
        "valid/plan.json": encode(world.plan),
        "valid/host.json": encode(world.material.host_approval["record"]),
        "valid/permission.json": encode(permission),
        "valid/preflight-rehearsal-only.json": encode(ready),
        "valid/preflight-unknown.json": encode(empty),
        "valid/preflight-denied.json": encode(denied),
        "valid/rehearsal-with-failures.json": encode(failed),
        "invalid/schema_violation--permission-live.json": broken(permission, mode="live"),
        "invalid/schema_violation--preflight-authorizes.json": broken(ready, authorizes_activation=True),
        "invalid/schema_violation--rehearsal-executed.json": broken(failed, executed=True),
        "invalid/schema_violation--rehearsal-fallback.json": broken(failed, fallbacks=1),
        "invalid/schema_violation--plan-other-baseline.json": broken(world.plan, baseline="none"),
    }
    world.close()
    return found
