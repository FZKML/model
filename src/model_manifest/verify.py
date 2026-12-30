"""Verify a manifest's closure, its data separation, and who qualified it."""

import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from fzkml_common import ContractError, Record, loads, sha256, verify
from policy import RightsEngine
from trust_boundary import Authority

from .containers import check_name
from .digests import build_digest, component, component_digest, tokenizer_digest, weights_digest

_ONE = ("config", "model_card", "license", "sbom", "provenance", "runtime", "tokenizer")
_AT_MOST_ONE = ("weights_index", "generation_config", "chat_template", "tokenizer_config", "vocabulary", "merges",
    "quantizer")
_FORMATS = {
    "weights": {"safetensors", "gguf"}, "adapter_weights": {"safetensors", "gguf"},
    "weights_index": {"json"}, "config": {"json"}, "adapter_config": {"json"},
    "generation_config": {"json"}, "tokenizer_config": {"json"}, "module_config": {"json"}, "chat_template": {"text"}, "vocabulary": {"json", "text"},
    "merges": {"text"}, "tokenizer": {"json", "sentencepiece"}, "model_card": {"markdown", "text"},
    "license": {"text", "markdown"}, "sbom": {"spdx_json", "cyclonedx_json"},
    "provenance": {"in_toto_json"}, "quantizer": {"source_archive"}, "training_code": {"source_archive"},
    "evaluation_output": {"json", "text"}, "runtime": {"runtime_image", "source_archive"},
}
_SHARD_NAME = re.compile(r"-0*([0-9]+)-of-0*([0-9]+)(?:\.|\Z)")
_INDEX = re.compile(rb"(?:[0-9a-f]{64}\n)*\Z")
_TRAINING_RIGHT = {
    "pretraining": "training", "fine_tuning": "fine_tuning", "validation": "training",
    "calibration": "training", "evaluation": "storage",
}


@dataclass
class Evidence:
    """Material a manifest refers to, keyed by digest."""

    records: Mapping[str, Record] = field(default_factory=dict)
    documents: Mapping[str, bytes] = field(default_factory=dict)

    def record(self, reference: dict[str, str], kind: str, missing: str) -> Record:
        record = self.records.get(reference["digest"])
        if record is None:
            raise ContractError(missing)
        verify(record)
        envelope = record["envelope"]
        if envelope["digest"] != reference["digest"] or envelope["kind"] != kind or (
            envelope["subject"]["id"] != reference["id"]
        ):
            raise ContractError(missing)
        return record

    def document(self, digest: str, missing: str) -> bytes:
        content = self.documents.get(digest)
        if content is None or sha256(content) != digest:
            raise ContractError(missing)
        return content


class Verifier:
    def __init__(self, engine: RightsEngine, authority: Authority, evidence: Evidence) -> None:
        self.engine = engine
        self.authority = authority
        self.evidence = evidence

    def manifest(self, record: Record, attestation: Any, now: str) -> None:
        """Accept only a closed, consistent manifest attested by its named builder."""
        self._structure(record)
        self._attested(record, attestation, now)
        for base in self._lineage(record, include_root=False):
            self._structure(base)
        exposed = self._exposed(record)
        held_out = self._hashes(
            use for use in record["payload"]["datasets"] if use["use"] == "evaluation"
        )
        if exposed & held_out:
            raise ContractError("train_evaluation_overlap")

    def qualified(
        self, record: Record, attestation: Any, qualification: Any, now: str
    ) -> None:
        """Accept a qualification only for the exact build it was made for."""
        self.manifest(record, attestation, now)
        reviewer = self.authority.verify(
            qualification, kind="model.qualification", role="reviewer", now=now
        )
        manifest = record["payload"]
        if reviewer.plane != "governance":
            raise ContractError("reviewer_outside_governance")
        if reviewer.controller == self.authority.principal(manifest["builder"]).controller:
            raise ContractError("reviewer_not_independent")
        envelope, finding = qualification["record"]["envelope"], qualification["record"]["payload"]
        if finding["build_digest"] != build_digest(manifest):
            raise ContractError("qualification_not_transferable")
        if envelope["decision"]["outcome"] != "PASS":
            raise ContractError("qualification_not_passed")
        if now >= finding["expires_at"]:
            raise ContractError("qualification_expired")
        if envelope["policy_epoch"] != self.authority.store.epoch:
            raise ContractError("stale_policy_epoch")
        # Overlap cannot be ruled out against data nobody listed.
        if not all(
            item["payload"]["training_data_disclosure"] == "complete" for item in self._lineage(record)
        ):
            raise ContractError("training_data_unknown")
        tested = [self._hashes([item]) for item in finding["evaluations"]]
        if not tested or not all(tested):
            raise ContractError("evaluation_empty")
        if self._exposed(record) & set().union(*tested):
            raise ContractError("train_evaluation_overlap")

    def rights(
        self, record: Record, decisions: Mapping[tuple[str, str], Record], principal: str, now: str
    ) -> None:
        """Require a live decision for every (identity, operation) this build depends on."""
        for identity, operation in sorted(self.required_rights(record)):
            decision = decisions.get((identity, operation))
            if decision is None:
                raise ContractError("rights_missing")
            with self.engine.using(
                decision, principal=principal, operation=operation, identity=identity, now=now
            ):
                pass

    def required_rights(self, record: Record) -> set[tuple[str, str]]:
        needed = set()
        # A base's components and training data affect this build too.
        for item in self._lineage(record):
            needed.update((part["identity"], "storage") for part in item["payload"]["components"])
            for use in item["payload"]["datasets"]:
                for split in self._splits(use):
                    needed.add((split["identity"], _TRAINING_RIGHT[use["use"]]))
        return needed

    # Structure

    def _structure(self, record: Record) -> None:
        verify(record)
        if record["envelope"]["kind"] != "model.manifest":
            raise ContractError("wrong_record_kind")
        manifest = record["payload"]
        items = manifest["components"]
        if any(left["name"] >= right["name"] for left, right in pairwise(items)):
            raise ContractError("unsorted_set", "components")
        roles = Counter(item["role"] for item in items)
        if any(roles[role] == 0 for role in (*_ONE, "weights")):
            raise ContractError("missing_component")
        if any(roles[role] > 1 for role in (*_ONE, *_AT_MOST_ONE)):
            raise ContractError("duplicate_component")
        for item in items:
            check_name(item["name"])
            if item["format"] not in _FORMATS[item["role"]]:
                raise ContractError("prohibited_format")
            if (item["shard"] is not None) != (item["role"] == "weights"):
                raise ContractError("unexpected_shard")
            source = self.engine.registry.require(item["identity"])["payload"]
            for part in ("name", "filename", "path"):
                check_name(source["locator"].get(part, ""))
            artifact = source["artifact"]
            if artifact != {"digest": item["artifact_digest"], "size": item["size"]}:
                raise ContractError("component_mismatch")
        self._shards(manifest)
        self._compatibility(manifest)

    def _shards(self, manifest: dict[str, Any]) -> None:
        shards = [item for item in manifest["components"] if item["role"] == "weights"]
        counts = {item["shard"]["count"] for item in shards}
        positions = sorted(item["shard"]["index"] for item in shards)
        if len(counts) != 1 or len({item["format"] for item in shards}) != 1:
            raise ContractError("inconsistent_shards")
        contents = {item["artifact_digest"] for item in shards}
        if len(set(positions)) != len(shards) or len(contents) != len(shards):
            raise ContractError("duplicate_shard")
        count = counts.pop()
        if positions != list(range(1, count + 1)):
            raise ContractError("missing_shard")
        for item in shards:
            named = _SHARD_NAME.search(item["name"])
            if named and [int(part) for part in named.groups()] != [item["shard"]["index"], count]:
                raise ContractError("inconsistent_shards", "name")
        index = [item for item in manifest["components"] if item["role"] == "weights_index"]
        if not index:
            if count > 1:
                raise ContractError("missing_component", "weights_index")
            return
        # The index is the publisher's own list, so a manifest cannot quietly drop a shard.
        content = loads(self.evidence.document(index[0]["artifact_digest"], "index_missing"))
        weight_map = content.get("weight_map") if isinstance(content, dict) else None
        if not isinstance(weight_map, dict) or not all(isinstance(v, str) for v in weight_map.values()):
            raise ContractError("malformed_index")
        if set(weight_map.values()) != {item["name"] for item in shards}:
            raise ContractError("missing_shard", "index")

    def _compatibility(self, manifest: dict[str, Any]) -> None:
        compatible = manifest["compatibility"]
        if compatible["tokenizer_digest"] != tokenizer_digest(manifest):
            raise ContractError("tokenizer_mismatch")
        if compatible["tokenizer_vocabulary_size"] > compatible["config_vocabulary_size"]:
            raise ContractError("tokenizer_mismatch")
        config = component_digest(manifest, ("config",))
        if compatible["config_digest"] != config:
            raise ContractError("config_mismatch")
        quantization = manifest["quantization"]
        quantizers = [item["name"] for item in manifest["components"] if item["role"] == "quantizer"]
        if quantizers != ([quantization["quantizer"]] if quantization else []):
            raise ContractError("quantizer_mismatch")
        weights = weights_digest(manifest)
        if quantization and quantization["source_weights_digest"] == weights:
            raise ContractError("quantizer_mismatch")
        base = {
            "weights_digest": weights, "config_digest": config,
            "tokenizer_digest": tokenizer_digest(manifest),
        }
        used = []
        for adapter in manifest["adapters"]:
            if adapter["base"] != base:
                raise ContractError("adapter_base_mismatch")
            for name, role in ((adapter["weights"], "adapter_weights"), (adapter["config"], "adapter_config")):
                if component(manifest, name)["role"] != role:
                    raise ContractError("missing_component")
                used.append(name)
        listed = [
            item["name"] for item in manifest["components"] if item["role"].startswith("adapter_")
        ]
        if sorted(used) != sorted(listed):
            raise ContractError("adapter_not_declared")

    def _attested(self, record: Record, attestation: Any, now: str) -> None:
        if attestation is None:
            raise ContractError("builder_not_verified")
        builder = self.authority.verify(
            attestation, kind="model.attestation", role="model_builder", now=now
        )
        envelope, payload = attestation["record"]["envelope"], attestation["record"]["payload"]
        if envelope["decision"]["outcome"] in ("DENY", "FAIL", "NO_DECISION"):
            raise ContractError("attestation_negative")
        # An older epoch is fine, because an attestation states a fact. A later one is not possible.
        if envelope["policy_epoch"] > self.authority.store.epoch:
            raise ContractError("future_policy_epoch")
        if builder.id != record["payload"]["builder"]:
            raise ContractError("builder_not_verified")
        wanted = {"id": record["envelope"]["subject"]["id"], "digest": record["envelope"]["digest"]}
        if payload["manifest"] != wanted or payload["build_digest"] != build_digest(record["payload"]):
            raise ContractError("attestation_mismatch")

    # Data separation

    def _lineage(self, record: Record, *, include_root: bool = True) -> Iterator[Record]:
        """Walk the exact base references. Digests make a cycle impossible."""
        if include_root:
            yield record
        while (base := record["payload"]["base_model"]) is not None:
            record = self.evidence.record(base, "model.manifest", "base_manifest_missing")
            yield record

    def _splits(self, use: dict[str, Any]) -> list[dict[str, Any]]:
        dataset = self.evidence.record(use["dataset"], "model.dataset", "dataset_missing")
        splits = {split["name"]: split for split in dataset["payload"]["splits"]}
        if len(splits) != len(dataset["payload"]["splits"]):
            raise ContractError("duplicate_split")
        if not set(use["splits"]) <= set(splits):
            raise ContractError("unknown_split")
        used = [splits[name] for name in use["splits"]]
        for split in used:
            source = self.engine.registry.require(split["identity"])["payload"]
            if source["artifact"] is None or source["artifact"]["digest"] != split["artifact_digest"]:
                raise ContractError("split_mismatch")
        return used

    def _hashes(self, uses: Any) -> set[bytes]:
        """Record hashes of every split used. A split without its index cannot be cleared."""
        found: set[bytes] = set()
        for use in uses:
            for split in self._splits(use):
                content = self.evidence.document(split["index_digest"], "split_index_missing")
                lines = content.splitlines()
                if not _INDEX.match(content) or any(a >= b for a, b in pairwise(lines)):
                    raise ContractError("malformed_index")
                if len(lines) != split["records"]:
                    raise ContractError("malformed_index")
                found.update(lines)
        return found

    def _exposed(self, record: Record) -> set[bytes]:
        """Everything any model in the lineage has seen, tuning and calibration included."""
        return self._hashes(
            use for item in self._lineage(record) for use in item["payload"]["datasets"]
            if use["use"] != "evaluation"
        )
