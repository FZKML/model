"""Task record fixtures. Valid here means well formed, never authorized."""

from broker_support import BrokerWorld, ceiling
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    world = BrokerWorld()
    decision = world.acquire(write=True)
    lease = decision.lease
    assert lease is not None
    name = lease["envelope"]["subject"]["id"]
    allowed = world.patch(name).receipt
    denied = world.patch(name, paths=["docs/a.md"]).receipt
    action = world.action(name)["record"]
    proposal = world.proposal()
    run = {"operations": ["run_worker"], "worker_profile": "testing"}
    limited = world.proposal(
        schema_version="1.1.0", per_run={"memory_bytes": 1 << 30, "wall_seconds": 60}, **run
    )
    working = world.start(name)
    settled = world.broker.settle(working, outcome="completed", used=ceiling(tokens=0), now=T1)
    order = world.speak("security", "task.order", {
        "lease": name, "action": "confirm_stopped", "schema_version": "1.1.0"}, "security_owner")["record"]
    world.start(name)
    ended = world.end(name)
    world.end(name, action="confirm_stopped", schema_version="1.1.0")
    confirmed = world.store.records.history("task.settlement")[-1]
    audit = world.broker.audit("synthetic:task:1", T1)
    world.close()

    old = copy(settled)
    old["payload"]["schema_version"] = "1.0.0"
    del old["payload"]["stated_by"]

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    without = copy(proposal)
    del without["payload"]["expires_at"]
    return {
        "valid/proposal.json": encode(proposal),
        "valid/lease-active.json": encode(lease),
        "valid/lease-cancelled.json": encode(ended),
        "valid/proposal-per-run.json": encode(limited),
        "valid/settlement.json": encode(settled),
        "valid/settlement-old-version.json": encode(reseal(old)),
        "valid/settlement-confirmed.json": encode(confirmed),
        "valid/order-confirm-stopped.json": encode(order),
        "invalid/schema_violation--confirm-in-old-version.json": broken(order, schema_version="1.0.0"),
        "invalid/unknown_field--stated-by-in-old-version.json": broken(settled, schema_version="1.0.0"),
        "invalid/schema_violation--stopped-says-the-agent.json": broken(settled, stated_by="agent"),
        "valid/audit.json": encode(audit),
        "invalid/unknown_field--per-run-in-old-version.json": broken(limited, schema_version="1.0.0"),
        "invalid/schema_violation--no-memory-limit.json": broken(limited, per_run={"wall_seconds": 60}),
        "invalid/schema_violation--settled-as-merged.json": broken(settled, outcome="merged"),
        "valid/action.json": encode(action),
        "valid/decision-allowed.json": encode(allowed),
        "valid/decision-denied.json": encode(denied),
        "invalid/schema_violation--merge-operation.json": broken(proposal, operations=["merge"]),
        "invalid/schema_violation--no-expiry.json": encode(reseal(without)),
        "invalid/schema_violation--branch-instead-of-commit.json": broken(proposal, base_sha="main"),
        "invalid/schema_violation--repository-spelling.json": broken(proposal, repository="git.invalid/Alpha/core"),
        "invalid/unknown_field--self-approved.json": broken(proposal, approved=True),
    }
