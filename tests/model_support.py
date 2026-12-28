"""Metadata-only model builds. No file here contains a model."""

import hashlib
import json
from typing import Any

from fzkml_common import Record, seal
from model_manifest import (
    Evidence, Verifier, build_digest, component_digest, tokenizer_digest, weights_digest,
)
from rights_support import RightsWorld
from source_support import artifact, subject
from support import copy, digest
from trust_boundary import Principal
from trust_support import LATER, T0, T1

BUILDER = "builder:one"
ROLES = {
    "adapter.json": ("adapter_config", "json"), "adapter.safetensors": ("adapter_weights", "safetensors"),
    "card.md": ("model_card", "markdown"), "config.json": ("config", "json"),
    "licence.txt": ("license", "text"), "merges.txt": ("merges", "text"),
    "provenance.json": ("provenance", "in_toto_json"), "quantizer.tar": ("quantizer", "source_archive"),
    "runtime.img": ("runtime", "runtime_image"), "sbom.json": ("sbom", "spdx_json"),
    "tokenizer.json": ("tokenizer", "json"), "vocab.json": ("vocabulary", "json"),
    "weights-1.safetensors": ("weights", "safetensors"), "weights-2.safetensors": ("weights", "safetensors"),
    "weights.index.json": ("weights_index", "json"),
}
INDEX = json.dumps({
    "metadata": {"total_size": 8},
    "weight_map": {"a": "weights-1.safetensors", "b": "weights-2.safetensors"},
}).encode()


def hashes(*records: str) -> bytes:
    lines = sorted(hashlib.sha256(item.encode()).hexdigest() for item in records)
    return "".join(f"{line}\n" for line in lines).encode()


class ModelWorld(RightsWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        super().__init__(store, ledger)
        for name, controller in (("builder", "org-w"), ("impostor", "org-x")):
            principal = Principal(
                BUILDER if name == "builder" else "builder:two", "execution",
                frozenset({"model_builder"}), controller, LATER,
            )
            self.authority.enroll(principal, name, name.encode().ljust(32, b"-"), LATER)
        self.records: dict[str, Record] = {}
        self.documents: dict[str, bytes] = {}
        self.verifier = Verifier(
            self.engine, self.authority, Evidence(self.records, self.documents)
        )

    def component(self, name: str, content: bytes | None = None, **changes: Any) -> dict[str, Any]:
        role, format = ROLES[name]
        content = content or (INDEX if name == "weights.index.json" else f"synthetic {name}".encode())
        revision = "r" + hashlib.sha256(content).hexdigest()[:8]
        source = self.add(artifact(content, name, revision, artifact_class="model"))
        stored = source["payload"]["artifact"]
        self.documents[stored["digest"]] = content
        shard = {"index": int(name[8]), "count": 2} if role == "weights" else None
        return {
            "name": name, "role": role, "identity": subject(source), "format": format, "shard": shard,
            "artifact_digest": stored["digest"], "size": stored["size"],
            "license": {"expression": "Apache-2.0", "evidence_digest": digest("f")}, **changes,
        }

    def dataset(self, name: str, **splits: tuple[str, ...]) -> Record:
        listed = []
        for split, records in splits.items():
            index = hashes(*records)
            source = self.add(artifact(index, f"{name}-{split}", artifact_class="dataset"))
            index_digest = source["payload"]["artifact"]["digest"]
            self.documents[index_digest] = index
            listed.append({
                "name": split, "identity": subject(source), "artifact_digest": index_digest,
                "records": len(records), "index_digest": index_digest,
            })
        return self.keep("model.dataset", f"synthetic:dataset:{name}", {
            "schema_version": "1.0.0", "name": name, "preprocessing_digest": None, "splits": listed,
            "license": {"expression": "NOASSERTION", "evidence_digest": None},
        })

    def keep(self, kind: str, name: str, payload: dict[str, Any]) -> Record:
        record = seal(
            kind=kind, subject_id=name, payload=payload, purpose="evidence",
            actor={"id": BUILDER, "role": "model_builder"}, policy_epoch=self.store.epoch, created_at=T0,
        )
        self.records[record["envelope"]["digest"]] = record
        return record

    def payload(self) -> dict[str, Any]:
        """A complete, valid build: two shards, one quantizer, one adapter, separate data."""
        train = self.dataset("train", main=("one", "two"), tuning=("three",))
        test = self.dataset("test", main=("four", "five"))
        return self.bind({
            "schema_version": "1.0.0", "name": "synthetic/tiny",
            "components": [self.component(name) for name in sorted(ROLES)],
            "compatibility": {"config_vocabulary_size": 64, "tokenizer_vocabulary_size": 60},
            "quantization": {
                "scheme": "int8", "bits": 8, "parameters_digest": digest("1"),
                "quantizer": "quantizer.tar", "source_weights_digest": digest("2"),
            },
            "adapters": [{
                "name": "style", "method": "lora", "weights": "adapter.safetensors", "config": "adapter.json",
            }],
            "base_model": None,
            "datasets": [
                use(train, "pretraining", "main"), use(train, "fine_tuning", "tuning"),
                use(test, "evaluation", "main"),
            ],
            "training_data_disclosure": "complete", "loads_repository_code": False, "builder": BUILDER,
        })

    @staticmethod
    def bind(manifest: dict[str, Any]) -> dict[str, Any]:
        """Declare the compatibility this set of components really has."""
        base = {
            "weights_digest": weights_digest(manifest),
            "config_digest": component_digest(manifest, ("config",)),
            "tokenizer_digest": tokenizer_digest(manifest),
        }
        manifest["compatibility"].update(
            config_digest=base["config_digest"], tokenizer_digest=base["tokenizer_digest"]
        )
        for adapter in manifest["adapters"]:
            adapter["base"] = base
        return manifest

    def manifest(self, payload: dict[str, Any] | None = None, name: str = "tiny") -> Record:
        return self.keep("model.manifest", f"synthetic:model:{name}", payload or self.payload())

    def swap(self, payload: dict[str, Any], name: str, content: bytes) -> dict[str, Any]:
        """The same manifest with one file replaced and nothing else updated."""
        changed: dict[str, Any] = copy(payload)
        position = [item["name"] for item in changed["components"]].index(name)
        shard = changed["components"][position]["shard"]
        changed["components"][position] = self.component(name, content, shard=shard)
        return changed

    def attest(self, manifest: Record, by: str = "builder", outcome: str = "NOT_APPLICABLE",
               ahead: int = 0, **changes: Any) -> Any:
        envelope = manifest["envelope"]
        payload = {
            "schema_version": "1.0.0", "build_digest": build_digest(manifest["payload"]),
            "manifest": {"id": envelope["subject"]["id"], "digest": envelope["digest"]}, **changes,
        }
        return self.authority.sign(by, seal(
            kind="model.attestation", subject_id="synthetic:attestation", payload=payload,
            purpose="evidence", policy_epoch=self.store.epoch + ahead, created_at=T0, outcome=outcome,
            actor={"id": BUILDER if by == "builder" else "builder:two", "role": "model_builder"},
        ))

    def qualify(self, manifest: Record, evaluation: Record, by: str = "reviewer", **changes: Any) -> Any:
        payload = {
            "build_digest": build_digest(manifest["payload"]), "expires_at": "2030-06-01T00:00:00Z",
            "evaluations": [{"dataset": ref(evaluation), "splits": ["main"]}],
        }
        outcome = changes.pop("outcome", "PASS")
        return self.say(by, "model.qualification", "reviewer", {**payload, **changes}, outcome=outcome)

    def check(self, payload: dict[str, Any], now: str = T1) -> None:
        manifest = self.manifest(payload)
        self.verifier.manifest(manifest, self.attest(manifest), now)


def ref(record: Record) -> dict[str, str]:
    return {"id": record["envelope"]["subject"]["id"], "digest": record["envelope"]["digest"]}


def use(dataset: Record, purpose: str, *splits: str) -> dict[str, Any]:
    return {"dataset": ref(dataset), "use": purpose, "splits": list(splits)}
