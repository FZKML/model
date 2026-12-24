"""Seal and verify records: an envelope plus its detached payload."""

from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path
from typing import Any

from .canonical import MAX_BYTES, canonical, envelope_digest, loads, payload_digest
from .errors import ContractError
from .schema import _VERSION, SCHEMAS, payload_schema, validate

ENVELOPE_VERSION = "1.0.0"

Record = dict[str, Any]


def _input_key(item: dict[str, Any]) -> tuple[str, str, str, str]:
    return item["role"], item["id"], item["revision"], item["digest"]


def _sorted_unique(items: list[Any], where: str) -> None:
    if any(left >= right for left, right in pairwise(items)):
        raise ContractError("unsorted_set", where)


class Reader:
    """Accepts exactly the envelope versions it was built for."""

    def __init__(self, versions: Iterable[str] = (ENVELOPE_VERSION,), root: Path = SCHEMAS) -> None:
        self.versions = frozenset(versions)
        self.root = root

    def load(self, data: bytes) -> Record:
        return self.verify(loads(data))

    def verify(self, record: Any) -> Record:
        """Return the record unchanged, or raise ContractError."""
        # Anything larger could be stored but never read back.
        if len(canonical(record)) > MAX_BYTES:
            raise ContractError("too_large")
        validate(record, "common/record-1.0.0.json", self.root)
        envelope, payload = record["envelope"], record["payload"]

        version = envelope.get("schema_version")
        if not isinstance(version, str) or not _VERSION.match(version):
            raise ContractError("schema_violation", "envelope/schema_version")
        if version not in self.versions:
            majors = {item.split(".")[0] for item in self.versions}
            known = version.split(".")[0] in majors
            raise ContractError("unsupported_version" if known else "unsupported_major", "envelope")
        validate(envelope, f"common/envelope-{version}.json", self.root)

        _sorted_unique([_input_key(item) for item in envelope["inputs"]], "inputs")
        _sorted_unique(envelope["decision"]["reasons"], "decision/reasons")
        _sorted_unique(envelope["decision"]["invalidated_by"], "decision/invalidated_by")
        supersedes = [item for item in envelope["inputs"] if item["role"] == "supersedes"]
        if len(supersedes) != (envelope["revision"] > 1) or any(
            item["id"] != envelope["subject"]["id"]
            or item["revision"] != str(envelope["revision"] - 1)
            for item in supersedes
        ):
            raise ContractError("broken_lineage")

        if envelope["digest"] != envelope_digest(envelope):
            raise ContractError("digest_mismatch", "envelope")
        if envelope["subject"]["digest"] != payload_digest(payload):
            raise ContractError("digest_mismatch", "payload")
        validate(
            payload, payload_schema(envelope["kind"], payload["schema_version"], self.root), self.root
        )
        verified: Record = record
        return verified


DEFAULT_READER = Reader()


def load(data: bytes) -> Record:
    return DEFAULT_READER.load(data)


def verify(record: Any) -> Record:
    return DEFAULT_READER.verify(record)


def reference(role: str, record: Record) -> dict[str, str]:
    """An ``inputs`` entry that pins another record."""
    envelope = record["envelope"]
    return {
        "role": role,
        "id": envelope["subject"]["id"],
        "revision": str(envelope["revision"]),
        "digest": envelope["digest"],
    }


def seal(
    *,
    kind: str,
    subject_id: str,
    payload: dict[str, Any],
    purpose: str,
    actor: dict[str, str],
    policy_epoch: int,
    created_at: str,
    inputs: Iterable[dict[str, str]] = (),
    outcome: str = "NOT_APPLICABLE",
    reasons: Iterable[str] = ("recorded",),
    invalidated_by: Iterable[str] = ("input_changed",),
    previous: Record | None = None,
) -> Record:
    """Build a verified record. The caller supplies the time, so output is reproducible."""
    items = {_input_key(item): dict(item) for item in inputs}
    revision = 1
    if previous is not None:
        link = reference("supersedes", previous)
        items[_input_key(link)] = link
        revision = previous["envelope"]["revision"] + 1
    envelope: dict[str, Any] = {
        "schema_version": ENVELOPE_VERSION,
        "kind": kind,
        "subject": {"id": subject_id, "digest": payload_digest(payload)},
        "revision": revision,
        "purpose": purpose,
        "actor": dict(actor),
        "policy_epoch": policy_epoch,
        "created_at": created_at,
        "inputs": [items[key] for key in sorted(items)],
        "decision": {
            "outcome": outcome,
            "reasons": sorted(set(reasons)),
            "invalidated_by": sorted(set(invalidated_by)),
        },
    }
    envelope["digest"] = envelope_digest(envelope)
    return verify({"envelope": envelope, "payload": payload})
