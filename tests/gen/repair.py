"""One synthetic repair packet. Its evidence comes from a mock, so nothing was tested."""

from fzkml_common import load
from patch_support import FIXED, PatchWorld
from patches import make_plan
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
    lease = world.lease("second", paths=["src"], base_sha=world.base)
    plan = make_plan(world.broker, lease, kind="refactor", goal="Synthetic goal", now=T1, steps=[
        {"path": "src/sum.py", "change": "modified", "why": "Synthetic reason"},
    ])
    release = world.speak("writer", "task.order", {"lease": worktree.lease_id, "action": "release"})
    cleaned = world.repairs.abandon(worktree, release, T1)
    withdrawn = world.store.records.history("repair.proposal")[-1]
    world.close()

    def broken(record: object = proposal, **changes: object) -> bytes:
        changed = copy(record)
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
        "valid/proposal-withdrawn.json": encode(withdrawn),
        "valid/plan.json": encode(plan),
        "invalid/schema_violation--withdrawn-in-old-version.json": broken(withdrawn, schema_version="1.0.0"),
        "invalid/schema_violation--unknown-finding.json": broken(
            tests={"findings": [{"path": "tests/a.py", "finding": "fine", "count": 1}], "original": None}),
        "invalid/unknown_field--plan-that-grants.json": broken(plan, granted=True),
        "invalid/schema_violation--plan-without-validation.json": broken(plan, validation=[]),
        "invalid/schema_violation--no-rollback.json": encode(reseal(without)),
        "invalid/schema_violation--branch-as-base.json": broken(base_sha="main"),
        "invalid/unknown_field--merged.json": broken(merged=True),
    }
