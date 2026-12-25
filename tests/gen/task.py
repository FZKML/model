"""Task record fixtures. Valid here means well formed, never authorized."""

from broker_support import BrokerWorld
from support import copy, encode, reseal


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
    ended = world.end(name)
    world.close()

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
        "valid/action.json": encode(action),
        "valid/decision-allowed.json": encode(allowed),
        "valid/decision-denied.json": encode(denied),
        "invalid/schema_violation--merge-operation.json": broken(proposal, operations=["merge"]),
        "invalid/schema_violation--no-expiry.json": encode(reseal(without)),
        "invalid/schema_violation--branch-instead-of-commit.json": broken(proposal, base_sha="main"),
        "invalid/schema_violation--repository-spelling.json": broken(proposal, repository="git.invalid/Alpha/core"),
        "invalid/unknown_field--self-approved.json": broken(proposal, approved=True),
    }
