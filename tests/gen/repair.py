"""One synthetic repair packet. Its evidence comes from a mock, so nothing was tested."""

from fzkml_common import load
from patch_support import FIXED, PatchWorld
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    world = PatchWorld()
    worktree = world.worktree()
    (worktree.files / "src/sum.py").write_bytes(FIXED)
    change = world.repairs.capture(worktree)
    evidence = world.before_and_after(change)
    proposal, _ = world.submit(worktree, **evidence)
    opened = world.store.records.head("repair.worktree", worktree.id)
    cleaned = world.repairs.close(worktree, T1)
    world.close()

    def broken(**changes: object) -> bytes:
        changed = copy(proposal)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    without = copy(proposal)
    del without["payload"]["rollback"]
    return {
        "valid/packet-1-evidence-before.json": encode(load(evidence["before"][0])),
        "valid/packet-2-evidence-after.json": encode(load(evidence["after"][0])),
        "valid/packet-3-proposal.json": encode(proposal),
        "valid/worktree-open.json": encode(opened),
        "valid/worktree-removed.json": encode(cleaned),
        "invalid/schema_violation--no-rollback.json": encode(reseal(without)),
        "invalid/schema_violation--branch-as-base.json": broken(base_sha="main"),
        "invalid/unknown_field--merged.json": broken(merged=True),
    }
