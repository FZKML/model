"""One task that went through and one that failed, on a mock worker."""

from typing import Any

from pipeline_support import EDIT, PipelineWorld, Prepared, Proposal
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    world = PipelineWorld()
    done = Prepared(world).grant().run().record
    requested = world.store.records.history("pipeline.task")[0]
    failed = Prepared(world, b"Other.\n", {"docs/a.md": b"x"}).grant().run().record
    work = Proposal(world, "documentation", {"docs/crlf.txt": b"one\r\nthree\r\n"})
    proposed = work.run().record
    captured = world.store.records.history("pipeline.proposal")[1]
    rejected = Proposal(world, "repair", EDIT, {"test_add": "failed"}, {"test_add": "failed"}).run().record
    world.close()

    def broken(record: Any = done, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    return {
        "valid/task-requested.json": encode(requested),
        "valid/task-succeeded.json": encode(done),
        "valid/task-failed.json": encode(failed),
        "valid/proposal-captured.json": encode(captured),
        "valid/proposal-succeeded.json": encode(proposed),
        "valid/proposal-rejected.json": encode(rejected),
        "invalid/schema_violation--text-of-a-failed-proposal.json": broken(rejected, text="sha256:" + "0" * 64),
        "invalid/schema_violation--success-without-proposal.json": broken(proposed, proposal=None),
        "invalid/unknown_field--merged.json": broken(proposed, merged=True),
        "invalid/schema_violation--unknown-state.json": broken(state="MERGED"),
        "invalid/schema_violation--branch-as-base.json": broken(base_sha="main"),
        "invalid/unknown_field--approved.json": broken(approved=True),
    }
