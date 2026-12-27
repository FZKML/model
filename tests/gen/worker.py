"""Worker record fixtures. They describe mock runs only."""

from support import copy, encode, reseal
from worker_support import WorkerWorld


def build() -> dict[str, bytes]:
    world = WorkerWorld()
    job, image = world.job(), world.image()["record"]
    succeeded = world.go(job).record
    world.backend.observed = {"network": "present"}
    refused = world.go().record
    host = world.host()
    world.close()
    nameless = copy(succeeded)
    del nameless["payload"]["worker"]

    def broken(**changes: object) -> bytes:
        changed = copy(job)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    source = job["payload"]["inputs"][0]
    return {
        "valid/job.json": encode(job),
        "valid/image-without-authentication.json": encode(image),
        "valid/run-succeeded-on-mock.json": encode(succeeded),
        "valid/run-refused-network.json": encode(refused),
        "valid/host.json": encode(host),
        "invalid/schema_violation--run-without-worker-identity.json": encode(reseal(nameless)),
        "invalid/unknown_field--network.json": broken(network="egress"),
        "invalid/unknown_field--writable-input.json": broken(inputs=[{**source, "access": "read_write"}]),
        "invalid/schema_violation--image-tag.json": broken(image="synthetic/worker:latest"),
        "invalid/schema_violation--path-as-input-name.json": broken(inputs=[{**source, "name": "../a"}]),
    }
