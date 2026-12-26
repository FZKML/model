"""Manifest, dataset, attestation and qualification fixtures. Metadata only."""

from candidate_support import SEEN, hub, index
from model_manifest import model_candidate, package_candidate
from model_support import ROLES, ModelWorld
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    world = ModelWorld()
    manifest = world.manifest()
    evaluation = world.dataset("fresh", main=("six",))

    def broken(change) -> bytes:  # type: ignore[no-untyped-def]
        record = copy(manifest)
        change(record["payload"])
        return encode(reseal(record))

    found, package = model_candidate(hub(), observed_at=SEEN), package_candidate(index(), observed_at=SEEN)
    approved = copy(found)
    approved["payload"]["status"] = "APPROVED"
    settled = {**copy(world.payload()), "schema_version": "1.1.0"}
    ROLES["tokenizer_config.json"] = ("tokenizer_config", "json")
    settled["components"] = sorted(
        [*settled["components"], world.component("tokenizer_config.json", b"{}")], key=lambda item: item["name"])
    del ROLES["tokenizer_config.json"]
    bad = "invalid/schema_violation--"
    return {
        "valid/manifest.json": encode(manifest),
        "valid/manifest-tokenizer-settings.json": encode(world.manifest(settled)),
        "valid/candidate-model.json": encode(found),
        "valid/candidate-package.json": encode(package),
        bad + "candidate-approved.json": encode(reseal(approved)),
        "valid/dataset.json": encode(evaluation),
        "valid/attestation.json": encode(world.attest(manifest)["record"]),
        "valid/qualification.json": encode(world.qualify(manifest, evaluation)["record"]),
        bad + "pickle-format.json": broken(lambda p: p["components"][-1].update(format="pickle")),
        bad + "loads-repository-code.json": broken(lambda p: p.update(loads_repository_code=True)),
        bad + "adapter-without-base.json": broken(lambda p: p["adapters"][0].pop("base")),
        bad + "path-in-file-name.json": broken(lambda p: p["components"][0].update(name="../weights")),
        "invalid/unknown_field--qualified-flag.json": broken(lambda p: p.update(qualified=True)),
    }
