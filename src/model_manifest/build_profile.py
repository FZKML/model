"""Bind a publisher's nomination to one verified local build and its runtime requirements."""

import json
from dataclasses import asdict, dataclass
from typing import Any

from fzkml_common import ContractError, Record, loads, reference, seal, verify

from . import candidate
from .digests import build_digest, component_digest, tokenizer_digest, weights_digest
from .verify import Evidence, Verifier

KIND = "model.build_profile"
TEMPLATE_ROLES = ("chat_template", "tokenizer_config")


@dataclass(frozen=True)
class RuntimePin:
    family: str
    revision: str
    dependency_lock: str
    system: str
    accelerator: str
    ram_bytes: int
    accelerator_bytes: int


def describe_build(
    nomination: Record, manifest: Record, attestation: Any, runtime: RuntimePin, verifier: Verifier, *, now: str,
) -> Record:
    """Verify an unconverted build and emit metadata. A profile grants no execution or acquisition."""
    verify(nomination)
    if nomination["envelope"]["kind"] != candidate.KIND:
        raise ContractError("wrong_record_kind")
    published = nomination["payload"]
    if nomination["envelope"]["created_at"] > now:
        raise ContractError("candidate_from_future")
    if published["source"]["host"] != "huggingface.co" or published["gated"] or published["needs_own_code"]:
        raise ContractError("candidate_incompatible")
    if published["parameters"] is None or published["license"] in (None, "NOASSERTION"):
        raise ContractError("candidate_metadata_missing")

    verifier.manifest(manifest, attestation, now)
    body = manifest["payload"]
    if body["loads_repository_code"]:
        raise ContractError("repository_code_refused")
    candidate.same_files(nomination, body)
    parts = {piece["name"]: piece for piece in body["components"]}
    for item in published["files"]:
        if item["role"] is None:
            continue
        part = parts[candidate.part_name(item["path"])]
        source = verifier.engine.registry.require(part["identity"])
        if source["payload"]["revision"] != published["source"]["revision"]:
            raise ContractError("candidate_revision_mismatch")
        license = part["license"]
        if license["expression"].casefold() != published["license"].casefold() or license["evidence_digest"] is None:
            raise ContractError("license_mismatch")
        if item["sha256"] is None:
            candidate.check_bytes(nomination, item["path"], verifier.evidence.document(part["artifact_digest"], "candidate_bytes_missing"))

    roles = {part["role"]: part for part in body["components"]}
    architecture, context = _architecture(verifier.evidence.document(roles["config"]["artifact_digest"], "config_missing"))
    _check_template(roles, verifier.evidence)
    engine = roles["runtime"]
    if verifier.engine.registry.require(engine["identity"])["payload"]["revision"] != runtime.revision:
        raise ContractError("runtime_revision_mismatch")
    dependencies = loads(verifier.evidence.document(runtime.dependency_lock, "dependency_lock_missing"))
    if not isinstance(dependencies, list) or not dependencies:
        raise ContractError("dependency_lock_invalid")
    if engine["license"]["expression"] == "NOASSERTION" or engine["license"]["evidence_digest"] is None:
        raise ContractError("runtime_license_missing")
    weights = next(part for part in body["components"] if part["role"] == "weights")
    result = seal(
        kind=KIND, subject_id=manifest["envelope"]["subject"]["id"], purpose="evidence",
        actor={"id": "producer:model-profile", "role": "producer"}, policy_epoch=verifier.authority.store.epoch,
        created_at=now, inputs=[reference("candidate", nomination), reference("manifest", manifest), reference("attestation", attestation["record"])],
        outcome="NO_DECISION", reasons=["build_metadata_verified"],
        invalidated_by=["manifest_changed", "artifact_changed", "runtime_changed", "rights_changed"],
        payload={
            "schema_version": "1.0.0", "authorizes_run": False, "source": published["source"],
            "architecture": architecture, "publisher_parameter_count": published["parameters"], "context_tokens": context,
            "model_license": published["license"], "weight_format": weights["format"], "build_digest": build_digest(body),
            "weights_digest": weights_digest(body), "tokenizer_digest": tokenizer_digest(body),
            "template_digest": component_digest(body, TEMPLATE_ROLES),
            "runtime": {**asdict(runtime), "artifact": engine["artifact_digest"], "license": engine["license"],
                        "dependencies": dependencies},
        },
    )
    names = [item["name"] for item in dependencies]
    if names != sorted(set(names)):
        raise ContractError("dependency_lock_invalid")
    if any(item["license"] == "NOASSERTION" for item in dependencies):
        raise ContractError("runtime_license_missing")
    return result


def _check_template(roles: dict[str, Any], evidence: Evidence) -> None:
    """Check template bytes without interpreting them or changing the build fingerprint."""
    embedded: str | None = None
    if "tokenizer_config" in roles:
        data = evidence.document(roles["tokenizer_config"]["artifact_digest"], "candidate_bytes_missing")
        embedded = _json_object(data, "template_invalid").get("chat_template")
        if embedded is not None and (not isinstance(embedded, str) or not embedded.strip()):
            raise ContractError("template_invalid")

    if "chat_template" not in roles:
        if embedded is None:
            raise ContractError("template_missing")
        return

    data = evidence.document(roles["chat_template"]["artifact_digest"], "candidate_bytes_missing")
    if len(data) > 1 << 20:
        raise ContractError("template_invalid")
    try:
        standalone = data.decode("utf-8")
    except UnicodeError:
        raise ContractError("template_invalid") from None
    if not standalone.strip():
        raise ContractError("template_invalid")
    if embedded is not None and standalone != embedded:
        raise ContractError("template_mismatch")


def _json_object(data: bytes, reason: str) -> dict[str, Any]:
    """Read bounded publisher JSON, which may contain floats, without duplicate keys."""
    if len(data) > 1 << 20:
        raise ContractError(reason)

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ContractError(reason)
        return values

    try:
        config = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ContractError(reason) from None
    if not isinstance(config, dict):
        raise ContractError(reason)
    return config


def _architecture(data: bytes) -> tuple[str, int]:
    """Read only the fields needed from digest-checked config JSON."""
    config = _json_object(data, "config_invalid")
    architecture = config.get("model_type")
    context = config.get("max_position_embeddings")
    if not isinstance(architecture, str) or type(context) is not int or context < 1:
        raise ContractError("config_invalid")
    if config.get("auto_map"):
        raise ContractError("repository_code_refused")
    # An original-build profile cannot describe publisher-side quantization as BF16.
    if any(config.get(field) is not None for field in ("quantization_config", "compression_config")):
        raise ContractError("converted_build")
    return architecture, context
