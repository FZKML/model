"""One task that went through and one that failed, on a mock worker."""

from pipeline_support import PipelineWorld, Prepared
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    world = PipelineWorld()
    done = Prepared(world).grant().run().record
    requested = world.store.records.history("pipeline.task")[0]
    failed = Prepared(world, b"Other.\n", {"docs/a.md": b"x"}).grant().run().record
    world.close()

    def broken(**changes: object) -> bytes:
        changed = copy(done)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    return {
        "valid/task-requested.json": encode(requested),
        "valid/task-succeeded.json": encode(done),
        "valid/task-failed.json": encode(failed),
        "invalid/schema_violation--unknown-state.json": broken(state="MERGED"),
        "invalid/schema_violation--branch-as-base.json": broken(base_sha="main"),
        "invalid/unknown_field--approved.json": broken(approved=True),
    }
