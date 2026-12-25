"""Manifest, dataset, attestation and qualification fixtures. Metadata only."""

from model_support import ModelWorld
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    world = ModelWorld()
    manifest = world.manifest()
    evaluation = world.dataset("fresh", main=("six",))

    def broken(change) -> bytes:  # type: ignore[no-untyped-def]
        record = copy(manifest)
        change(record["payload"])
        return encode(reseal(record))

    bad = "invalid/schema_violation--"
    return {
        "valid/manifest.json": encode(manifest),
        "valid/dataset.json": encode(evaluation),
        "valid/attestation.json": encode(world.attest(manifest)["record"]),
        "valid/qualification.json": encode(world.qualify(manifest, evaluation)["record"]),
        bad + "pickle-format.json": broken(lambda p: p["components"][-1].update(format="pickle")),
        bad + "loads-repository-code.json": broken(lambda p: p.update(loads_repository_code=True)),
        bad + "adapter-without-base.json": broken(lambda p: p["adapters"][0].pop("base")),
        bad + "path-in-file-name.json": broken(lambda p: p["components"][0].update(name="../weights")),
        "invalid/unknown_field--qualified-flag.json": broken(lambda p: p.update(qualified=True)),
    }
