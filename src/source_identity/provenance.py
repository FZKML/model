"""Bind derived bytes to exact observations and a versioned transform."""

from collections.abc import Iterable
from itertools import islice
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify

from .registry import IDENTITY, OCCURRENCE, Registry

KIND = "source.derivation"
MAX_MATERIALS = 64
_ADDITIONAL_DOMAINS = ("mathematics", "privacy", "secure_aggregation", "machine_learning")
_PARENT_ROLES = ("container", "repository", "within")


def _observed(registry: Registry, occurrence_id: str, at: str) -> Record:
    record = registry.ledger.head(OCCURRENCE, occurrence_id)
    if record is None:
        raise ContractError("unknown_occurrence")
    body, envelope = record["payload"], record["envelope"]
    if parse_time(body["observed_at"]) > parse_time(at):
        raise ContractError("observation_in_future")
    if body["status"] not in ("consistent", "moved_ref"):
        raise ContractError("occurrence_conflicted")
    identity = registry.require(body["identity"])
    source = identity["payload"]
    if (source["owner"], source["revision"], (source["artifact"] or {}).get("digest")) != (
        body["owner"], body["revision"], body["artifact_digest"],
    ) or not source["artifact"]:
        raise ContractError("occurrence_identity_mismatch")
    if reference("identity", identity) not in envelope["inputs"]:
        raise ContractError("occurrence_identity_mismatch")
    parents = registry._parents(source, body["within"])
    reported = [link for link in envelope["inputs"] if link["role"] in _PARENT_ROLES]
    if sorted(reported, key=lambda link: link["role"]) != sorted(parents, key=lambda link: link["role"]):
        raise ContractError("occurrence_identity_mismatch")
    if registry.store is None:
        raise ContractError("governance_required")
    if registry.store.is_revoked(envelope["digest"]) or registry.store.is_revoked(occurrence_id):
        raise ContractError("source_withdrawn")
    outstanding = [identity]
    visited = set()
    while outstanding:
        obj = outstanding.pop()
        proof = obj["envelope"]
        key = proof["subject"]["id"]
        if key in visited:
            continue
        visited.add(key)
        if registry.store.is_revoked(key) or registry.store.is_revoked(proof["digest"]):
            raise ContractError("source_withdrawn")
        locator = obj["payload"]["locator"]
        if parent := locator.get("container") or locator.get("repository"):
            ancestor = registry.ledger.head(IDENTITY, parent)
            if ancestor is None:
                raise ContractError("unknown_identity")
            outstanding.append(ancestor)
        if obj is identity and body["within"] is not None:
            outstanding.append(registry.require(body["within"]["identity"]))
    return record


def record_derivation(
    registry: Registry, *, output: str, material: Iterable[str], transform_code: str, transform_config: str,
    content: bytes, actor: dict[str, str], at: str, research_domain: str | None = None,
) -> Record:
    """Record provenance of caller-provided bytes. No transformation or rights decision runs here."""
    names = list(islice(material, MAX_MATERIALS + 1))
    if not 0 < len(names) <= MAX_MATERIALS or len(names) != len(set(names)):
        raise ContractError("invalid_materials")
    if registry.store is None or registry.ledger.db is not registry.store.db:
        raise ContractError("governance_required")
    with registry.store.transaction():
        found = _observed(registry, output, at)
        used = [_observed(registry, name, at) for name in sorted(names)]
        produced = found["payload"]["identity"]
        if any(row["payload"]["identity"] == produced for row in used):
            raise ContractError("self_derivation")
        exact = registry.require(produced, content)
        payload: dict[str, Any] = {
            "schema_version": "1.0.0", "output": produced, "artifact": exact["payload"]["artifact"],
            "material": len(used), "transform_code": transform_code, "transform_config": transform_config,
        }
        if research_domain is not None:
            version = "1.2.0" if research_domain in _ADDITIONAL_DOMAINS else "1.1.0"
            payload.update(schema_version=version, research_domain=research_domain)
        links = [reference("output", found), *(reference("material", row) for row in used)]
        digest = sha256(canonical([payload, links]))
        subject = "source:derivation:" + digest[7:]
        if prior := registry.ledger.head(KIND, subject):
            return verify_derivation(registry, prior, now=at)
        record = seal(kind=KIND, subject_id=subject, payload=payload, purpose="evidence", actor=actor,
                      policy_epoch=registry.ledger.epoch, created_at=at, inputs=links, outcome="NO_DECISION",
                      reasons=["lineage_recorded"], invalidated_by=["source_withdrawn", "source_conflict_reported"])
        registry.ledger.append(record)
        return record


def verify_derivation(registry: Registry, record: Record, *, now: str) -> Record:
    """Recheck a stored receipt against exact occurrences and current source standing."""
    verify(record)
    if registry.store is None or registry.ledger.db is not registry.store.db:
        raise ContractError("governance_required")
    envelope, body = record["envelope"], record["payload"]
    if envelope["kind"] != KIND:
        raise ContractError("wrong_record_kind")
    if parse_time(envelope["created_at"]) > parse_time(now):
        raise ContractError("observation_in_future")
    with registry.store.transaction():
        stored = registry.ledger.head(KIND, envelope["subject"]["id"])
        if stored != record:
            raise ContractError("unknown_derivation")
        if registry.store.is_revoked(envelope["digest"]) or registry.store.is_revoked(envelope["subject"]["id"]):
            raise ContractError("source_withdrawn")
        outputs = [link for link in envelope["inputs"] if link["role"] == "output"]
        materials = [link for link in envelope["inputs"] if link["role"] == "material"]
        if len(outputs) != 1 or len(materials) != body["material"] or len(envelope["inputs"]) != 1 + len(materials):
            raise ContractError("derivation_links_mismatch")
        digest = sha256(canonical([body, [*outputs, *materials]]))
        if envelope["subject"]["id"] != "source:derivation:" + digest[7:]:
            raise ContractError("derivation_links_mismatch")
        for link in [*outputs, *materials]:
            occurrence = _observed(registry, link["id"], envelope["created_at"])
            if reference(link["role"], occurrence) != link:
                raise ContractError("derivation_links_mismatch")
            if (link["role"] == "output") != (occurrence["payload"]["identity"] == body["output"]):
                raise ContractError("derivation_links_mismatch")
        if registry.require(body["output"])["payload"]["artifact"] != body["artifact"]:
            raise ContractError("artifact_mismatch")
        return stored
