"""Manifest, protocol, run and delta fixtures. No build took place."""

import toy_reproduction as toy
from support import ACTOR, NOW, copy, encode, reseal

from fzkml_common import seal
from reproduction import seal_delta


def _record(kind: str, name: str, payload: dict) -> dict:
    return seal(
        kind=f"environment.{kind}", subject_id=f"synthetic:environment:{name}", payload=payload,
        purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
    )


def build() -> dict[str, bytes]:
    here, there = toy.manifest(), toy.other_target()
    manifests = [_record("manifest", "one", here), _record("manifest", "two", there)]
    same, crossing = toy.protocol(), toy.protocol(tolerance=(1, 1))

    def delta(protocol: dict, runs: list[dict]) -> bytes:
        records = [_record("run", item["slot"], item) for item in runs]
        return encode(
            seal_delta(_record("protocol", "rerun", protocol), manifests, records, actor=ACTOR, created_at=NOW)
        )

    vague, looser = copy(manifests[0]), copy(_record("protocol", "rerun", same))
    del vague["payload"]["randomness"]
    looser["payload"]["question"] = "scientific_replication"
    measured = {**toy.failed(same, "clean-1"), "schema_version": "1.1.0",
                "resources": {"wall_ms": 50, "cpu_ms": 40, "peak_memory_bytes": 1 << 20}}
    unspent = copy(_record("run", "clean-1", measured))
    del unspent["payload"]["resources"]
    return {
        "valid/run-failed-with-resources.json": encode(_record("run", "clean-1", measured)),
        "invalid/schema_violation--run-silent-on-resources.json": encode(reseal(unspent)),
        "valid/manifest.json": encode(manifests[0]),
        "valid/protocol-byte-reproduction.json": encode(_record("protocol", "bytes", same)),
        "valid/protocol-semantic-equivalence.json": encode(_record("protocol", "values", crossing)),
        "valid/run.json": encode(_record("run", "clean-1", toy.run(same, "clean-1"))),
        "valid/run-failed.json": encode(_record("run", "clean-1", toy.failed(same, "clean-1"))),
        "valid/delta-byte-equal.json": delta(same, toy.runs(same)),
        "valid/delta-new-comparison.json": delta(same, toy.runs(same, there)),
        "valid/delta-across-targets.json": delta(crossing, toy.runs(crossing, there)),
        "invalid/schema_violation--manifest-silent-on-seeds.json": encode(reseal(vague)),
        "invalid/schema_violation--replication-as-a-rerun.json": encode(reseal(looser)),
    }
