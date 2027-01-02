"""Bind a synthetic packaging proposal to existing model manifest records."""

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify
from model_manifest import build_digest, component_digest, tokenizer_digest, weights_digest
from model_manifest.digests import component

MANIFEST = "model_release.manifest"
_MODEL = "model.manifest"
_APPROVAL = "model.qualification"
_ROLES = ("chat_template", "config", "provenance", "runtime", "sbom", "tokenizer", "license")
_UNQUANTIZED = {"fp32", "fp16", "bf16"}
_QUANTIZED = {"int8": 8, "int4": 4}
_ORDER = ("merge_adapter", "convert", "quantize")
_FORMAT = {"llama_cpp": "gguf", "vllm": "safetensors"}


def digest(record: Record) -> str:
    return record["envelope"]["digest"]


def synthetic(record: Record, kind: str) -> None:
    verify(record)
    envelope = record["envelope"]
    if envelope["kind"] != kind:
        raise ContractError("release_record_kind")
    if envelope["purpose"] != "synthetic_test" and not envelope["subject"]["id"].startswith("synthetic:"):
        raise ContractError("release_synthetic_only")


def _parts(record: Record) -> dict[str, Any]:
    synthetic(record, _MODEL)
    model = record["payload"]
    roles: dict[str, list[dict]] = {}
    for item in model["components"]:
        roles.setdefault(item["role"], []).append(item)
        if item["license"]["expression"] == "NOASSERTION" or not item["license"]["evidence_digest"]:
            raise ContractError("release_license_unassessed")
    if any(len(roles.get(role, ())) != 1 for role in _ROLES):
        raise ContractError("release_component_missing")
    shards = roles.get("weights", [])
    if (not shards or any(item["shard"] is None or item["shard"]["count"] != len(shards) for item in shards)
            or {item["shard"]["index"] for item in shards} != set(range(1, len(shards) + 1))
            or len({item["artifact_digest"] for item in shards}) != len(shards)
            or len({item["format"] for item in shards}) != 1
            or (len(shards) > 1 and len(roles.get("weights_index", ())) != 1)):
        raise ContractError("release_shards_mismatch")
    for group in ("chat_template", "generation_config", "tokenizer_config", "weights_index", "quantizer"):
        if len(roles.get(group, ())) > 1:
            raise ContractError("release_component_ambiguous")
    tokenizer = tokenizer_digest(model)
    config = component_digest(model, ("config",))
    if (tokenizer != model["compatibility"]["tokenizer_digest"] or config != model["compatibility"]["config_digest"]
            or model["compatibility"]["tokenizer_vocabulary_size"] > model["compatibility"]["config_vocabulary_size"]):
        raise ContractError("release_model_identity")
    return {
        "build": build_digest(model), "weights": weights_digest(model), "tokenizer": tokenizer,
        "template": roles["chat_template"][0]["artifact_digest"],
        "settings": component_digest(model, ("generation_config", "tokenizer_config")),
        "config": config, "image": roles["runtime"][0]["artifact_digest"], "format": shards[0]["format"],
        "weight_bytes": sum(item["size"] for item in shards),
        "sbom": roles["sbom"][0]["artifact_digest"], "provenance": roles["provenance"][0]["artifact_digest"],
        "licenses": sha256(canonical(sorted(
            [item["role"], item["name"], item["license"]["expression"], item["license"]["evidence_digest"]]
            for item in model["components"]
        ))),
    }


def _approved(record: Record, build: str, now: str, epoch: int, code: str) -> None:
    synthetic(record, _APPROVAL)
    envelope, claim = record["envelope"], record["payload"]
    if (envelope["decision"]["outcome"] != "PASS" or envelope["policy_epoch"] != epoch
            or not envelope["created_at"] <= now < claim["expires_at"] or claim["build_digest"] != build):
        raise ContractError(code)


def _lineage(body: dict, model: dict, adapter: Record | None, approval: Record | None, *, now: str, epoch: int) -> None:
    stages, precisions = body["conversion"], (body["source_precision"], body["precision"])
    operations = [step["operation"] for step in stages]
    if operations != [step for step in _ORDER if step in operations]:
        raise ContractError("release_conversion_order")
    if (adapter is not None) != ("merge_adapter" in operations) or (adapter is None) != (approval is None):
        raise ContractError("release_adapter_missing")
    if adapter is not None and approval is not None:
        synthetic(adapter, _MODEL)
        synthetic(approval, _APPROVAL)
        variant = _parts(adapter)
        spec = adapter["payload"]["adapters"]
        expected = body["source_parts"]
        parent = adapter["payload"]["base_model"]
        if (len(spec) != 1 or variant["weights"] != expected["weights"] or adapter["payload"]["loads_repository_code"]
                or parent is None or parent["digest"] != body["base"]
                or variant["tokenizer"] != expected["tokenizer"] or variant["config"] != expected["config"]
                or spec[0]["base"] != {"weights_digest": expected["weights"], "config_digest": expected["config"],
                                       "tokenizer_digest": expected["tokenizer"]}
                or component(adapter["payload"], spec[0]["weights"])["role"] != "adapter_weights"
                or component(adapter["payload"], spec[0]["config"])["role"] != "adapter_config"):
            raise ContractError("release_adapter_base")
        _approved(approval, variant["build"], now, epoch, "release_adapter_approval")

    current = body["source_parts"]["weights"]
    visited = {current}
    for step in stages:
        if step["input"] != current or step["output"] in visited:
            raise ContractError("release_conversion_lineage")
        current = step["output"]
        visited.add(current)
    if current != body["build_parts"]["weights"]:
        raise ContractError("release_conversion_lineage")

    quantization = model["quantization"]
    source, target = precisions
    if target in _QUANTIZED:
        if (not quantization or not operations or operations[-1] != "quantize"
                or quantization["bits"] != _QUANTIZED[target]
                or quantization["source_weights_digest"] != stages[-1]["input"]
                or quantization["parameters_digest"] != stages[-1]["recipe"]):
            raise ContractError("release_quantization_lineage")
        converter = component(model, quantization["quantizer"])
        if converter["role"] != "quantizer" or converter["artifact_digest"] != stages[-1]["tool"]:
            raise ContractError("release_quantization_lineage")
    elif quantization is not None or "quantize" in operations or (source != target and "convert" not in operations):
        raise ContractError("release_precision_mismatch")


def package(
    base: Record, build: Record, *, name: str, runtime: dict, source_precision: str, precision: str,
    precision_evidence: str, conversion: list[dict], created_at: str, expires_at: str, policy_epoch: int,
    adapter: Record | None = None, approval: Record | None = None, fallback: Record | None = None,
    fallback_approval: Record | None = None,
) -> Record:
    """Verify synthetic metadata and seal an immutable release identity."""
    source, built = _parts(base), _parts(build)
    if (base["payload"]["quantization"] or base["payload"]["adapters"] or build["payload"]["adapters"]
            or base["payload"]["loads_repository_code"] or build["payload"]["loads_repository_code"]):
        raise ContractError("release_requires_shared_checkpoint")
    if digest(base) != digest(build) and build["payload"]["base_model"] != {
        "id": base["envelope"]["subject"]["id"], "digest": digest(base),
    }:
        raise ContractError("release_base_manifest_mismatch")
    if source_precision not in _UNQUANTIZED or any(source[key] != built[key] for key in ("tokenizer", "template", "settings", "config")):
        raise ContractError("release_tokenization_identity")
    if not parse_time(created_at) < parse_time(expires_at):
        raise ContractError("release_expiration")
    if not isinstance(runtime, dict):
        raise ContractError("release_runtime_mismatch")
    if (fallback is None) != (fallback_approval is None):
        raise ContractError("release_fallback_approval")
    if fallback is not None and fallback_approval is not None:
        synthetic(fallback, MANIFEST)
        if (fallback["payload"]["base"] != digest(base) or fallback["payload"]["runtime"]["device"] != runtime.get("device")
                or fallback["envelope"]["created_at"] >= created_at):
            raise ContractError("release_fallback_mismatch")
        _approved(fallback_approval, fallback["payload"]["build_parts"]["build"], created_at, policy_epoch,
                  "release_fallback_approval")
    inputs = [reference(role, item) for role, item in (
        ("base", base), ("build", build), ("merged_adapter", adapter), ("adapter_approval", approval),
        ("previous_release", fallback), ("previous_release_approval", fallback_approval),
    ) if item is not None]
    body = {
        "schema_version": "1.0.0", "basis": "synthetic", "name": name, "base": digest(base), "build": digest(build),
        "source_parts": source, "build_parts": built, "runtime": deepcopy(runtime), "source_precision": source_precision,
        "precision": precision, "precision_evidence": precision_evidence, "conversion": deepcopy(conversion),
        "adapter": None if adapter is None else digest(adapter), "approval": None if approval is None else digest(approval),
        "fallback": None if fallback is None else digest(fallback), "expires_at": expires_at,
        "fallback_approval": None if fallback_approval is None else digest(fallback_approval),
    }
    record = seal(kind=MANIFEST, subject_id=f"synthetic:release:{name}", payload=body, purpose="synthetic_test",
                  created_at=created_at, policy_epoch=policy_epoch, actor={"id": "synthetic:packager", "role": "producer"},
                  outcome="NO_DECISION", reasons=["rehearsal_only"], inputs=inputs)
    if runtime["image"] != built["image"] or _FORMAT[runtime["engine"]] != built["format"]:
        raise ContractError("release_runtime_mismatch")
    _lineage(body, build["payload"], adapter, approval, now=created_at, epoch=policy_epoch)
    return record


def check_package(record: Record, evidence: Mapping[str, Record], now: str, policy_epoch: int,
                  revoked: frozenset[str]) -> None:
    """Rebuild the identity from its sources and check current rehearsal dispositions."""
    synthetic(record, MANIFEST)
    body, envelope = record["payload"], record["envelope"]
    def get(name: str) -> Record | None:
        key = body[name]
        if key is None:
            return None
        found = evidence.get(key)
        if found is None:
            raise ContractError("release_evidence_missing")
        synthetic(found, {"fallback": MANIFEST, "approval": _APPROVAL, "fallback_approval": _APPROVAL}.get(name, _MODEL))
        if digest(found) != key:
            raise ContractError("release_evidence_missing")
        return found

    base, build = get("base"), get("build")
    if base is None or build is None:
        raise ContractError("release_evidence_missing")
    adapter, approval = get("adapter"), get("approval")
    expected = package(base, build, name=body["name"], runtime=body["runtime"], source_precision=body["source_precision"],
                       precision=body["precision"], precision_evidence=body["precision_evidence"],
                       conversion=body["conversion"], created_at=envelope["created_at"], expires_at=body["expires_at"],
                       policy_epoch=envelope["policy_epoch"], adapter=adapter, approval=approval, fallback=get("fallback"),
                       fallback_approval=get("fallback_approval"))
    if digest(expected) != digest(record):
        raise ContractError("release_identity_mismatch")
    parse_time(now)
    if envelope["created_at"] > now:
        raise ContractError("release_not_yet_valid")
    if envelope["policy_epoch"] != policy_epoch:
        raise ContractError("release_stale_policy")
    if now >= body["expires_at"]:
        raise ContractError("release_expired")
    if approval is not None and now >= approval["payload"]["expires_at"]:
        raise ContractError("release_adapter_expired")
    pins = {digest(record), digest(base), digest(build), body["precision_evidence"], body["runtime"]["binary"],
            body["runtime"]["image"], *body["source_parts"].values(), *body["build_parts"].values()}
    for step in body["conversion"]:
        pins.update(step[key] for key in ("input", "output", "tool", "recipe", "provenance"))
    for source in (base, build, adapter):
        if source is not None:
            pins.add(digest(source))
            for item in source["payload"]["components"]:
                pins.update((item["artifact_digest"], item["license"]["evidence_digest"], item["identity"]))
    if approval is not None:
        pins.add(digest(approval))
    if pins & revoked:
        raise ContractError("release_revoked")

def fallback_eligible(release: Record, evidence: Mapping[str, Record], now: str, epoch: int, revoked: frozenset[str]) -> bool:
    """This result supports a simulated rollback, with no operational authority."""
    body = release["payload"]
    approval = evidence.get(body["fallback_approval"])
    prior = evidence.get(body["fallback"])
    if approval is None or prior is None or digest(approval) in revoked or digest(prior) in revoked:
        return False
    try:
        _approved(approval, prior["payload"]["build_parts"]["build"], now, epoch, "release_fallback_approval")
    except ContractError:
        return False
    return True
