"""Deterministic source identities."""

import hashlib
import re
from typing import Any

from fzkml_common import ContractError, Record, canonical, seal, sha256, verify

from .paths import member_path

_DOMAIN = b"fzkml.source.v1\n"
_FLOATING = re.compile(r"(?i)(latest|head|main|master|trunk|stable|nightly|current|tip|dev)\Z")


def git_object_id(kind: str, content: bytes, object_format: str = "sha1") -> str:
    """Git's own object id: the hash of ``<kind> <length>\\0<content>``."""
    if kind not in ("blob", "tree", "commit") or object_format not in ("sha1", "sha256"):
        raise ContractError("unsupported_git_object")
    data = f"{kind} {len(content)}\0".encode() + content
    return hashlib.new(object_format, data, usedforsecurity=False).hexdigest()


def _hash(key: dict[str, Any]) -> str:
    return hashlib.sha256(_DOMAIN + canonical(key)).hexdigest()


def coordinate(payload: dict[str, Any]) -> str:
    """The published name: everything that should fix the bytes."""
    return _hash({
        name: payload[name] for name in ("type", "ecosystem", "owner", "locator", "revision")
    })


def identity_id(payload: dict[str, Any]) -> str:
    artifact = payload["artifact"]
    digest = artifact["digest"] if artifact else None
    return f"source:{payload['type']}:{_hash({'coordinate': coordinate(payload), 'digest': digest})}"


def make_identity(
    *,
    type: str,
    ecosystem: str,
    owner: str,
    locator: dict[str, Any],
    revision: str,
    content: bytes | None,
    actor: dict[str, str],
    purpose: str,
    observed_at: str,
    policy_epoch: int,
) -> Record:
    """Build an identity from the bytes themselves, so digests are computed, not claimed."""
    native = None
    if type.startswith("git_") and content is not None:
        algorithm = locator.get("object_format", "")
        value = git_object_id(type[4:], content, algorithm)
        native = {"algorithm": f"git-{algorithm}", "value": value}
    payload: dict[str, Any] = {
        "schema_version": "1.0.0", "type": type, "ecosystem": ecosystem, "owner": owner,
        "locator": locator, "revision": revision, "native_digest": native,
        "artifact": None if content is None else {"digest": sha256(content), "size": len(content)},
    }
    payload["coordinate"] = coordinate(payload)
    return verify_identity(seal(
        kind="source.identity", subject_id=identity_id(payload), payload=payload, purpose=purpose,
        actor=actor, policy_epoch=policy_epoch, created_at=observed_at,
    ))


def verify_identity(record: Record) -> Record:
    """Check what the schema cannot: derived ids, native digests and path rules."""
    verify(record)
    if record["envelope"]["kind"] != "source.identity":
        raise ContractError("wrong_record_kind")
    payload = record["payload"]
    if _FLOATING.match(payload["revision"]):
        raise ContractError("floating_revision")
    if payload["type"].startswith("git_"):
        native, locator = payload["native_digest"], payload["locator"]
        if (
            native["value"] != payload["revision"]
            or native["algorithm"] != f"git-{locator['object_format']}"
            or len(native["value"]) != {"sha1": 40, "sha256": 64}[locator["object_format"]]
        ):
            raise ContractError("native_digest_mismatch")
    if payload["type"] == "archive_member":
        member_path(payload["locator"]["path"])
    if payload["coordinate"] != coordinate(payload):
        raise ContractError("identity_mismatch", "coordinate")
    if record["envelope"]["subject"]["id"] != identity_id(payload):
        raise ContractError("identity_mismatch", "subject")
    return record
