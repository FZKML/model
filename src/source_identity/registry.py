"""Append-only registry of identities and the occasions they were observed."""

import hashlib
import re
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, reference, seal, sha256

from trust_boundary import GovernanceStore

from .identity import verify_identity
from .paths import member_path

IDENTITY = "source.identity"
OCCURRENCE = "source.occurrence"
RESOLUTION = "source.resolution"
_ID = re.compile(r"source:[a-z_]{1,32}:[0-9a-f]{64}\Z")
_CONFLICTS = ("changed_bytes", "conflicting_metadata")


def _hash(value: Any) -> str:
    return hashlib.sha256(b"fzkml.occurrence.v1\n" + canonical(value)).hexdigest()


class Registry:
    def __init__(self, ledger: Ledger, store: GovernanceStore | None = None) -> None:
        """Without ``store`` nothing can be known about revocation, so no resolution counts."""
        self.ledger = ledger
        self.store = store

    def observe(
        self,
        identity: Record,
        *,
        origin: str,
        audience: str,
        requested_ref: str | None = None,
        within: dict[str, str] | None = None,
    ) -> Record:
        """Record one observation. Conflicts are kept as evidence, never resolved silently.

        Purpose, actor and time come from the identity record that the observer built.
        """
        verify_identity(identity)
        envelope, payload = identity["envelope"], identity["payload"]
        subject = envelope["subject"]["id"]
        alias = None
        if requested_ref is not None:
            alias = _hash({"owner": payload["owner"], "origin": origin, "ref": requested_ref})
        if within is not None:
            if payload["type"] not in ("git_blob", "git_tree"):
                raise ContractError("containment_not_applicable")
            member_path(within["path"])
        body: dict[str, Any] = {
            "schema_version": "1.0.0", "identity": subject, "owner": payload["owner"],
            "revision": payload["revision"],
            "artifact_digest": payload["artifact"]["digest"] if payload["artifact"] else None,
            "origin": origin, "requested_ref": requested_ref, "within": within, "alias": alias,
            "audience": audience, "observed_at": envelope["created_at"],
        }
        # Native digest and size are included so that conflicting reports stay distinct.
        occurrence = "source:occurrence:" + _hash({
            **body, "purpose": envelope["purpose"], "actor": envelope["actor"],
            "native": payload["native_digest"], "artifact": payload["artifact"],
        })
        with self.ledger.transaction():
            repeated = self.ledger.head(OCCURRENCE, occurrence)
            if repeated:
                return repeated
            links = self._parents(payload, within)
            status, previous = self._status(identity, alias)
            known = self.ledger.head(IDENTITY, subject)
            if known is None:
                self.ledger.append(identity)
                known = identity
            links.append(reference("identity", known))
            if previous:
                links.append(reference("previous_target", previous))
            record = seal(
                kind=OCCURRENCE, subject_id=occurrence, payload={**body, "status": status},
                purpose=envelope["purpose"], actor=envelope["actor"],
                policy_epoch=envelope["policy_epoch"], created_at=envelope["created_at"],
                inputs=links, reasons=[status],
                invalidated_by=["input_changed", "source_conflict_reported"],
            )
            self.ledger.append(record)
        return record

    def _parents(
        self, payload: dict[str, Any], within: dict[str, str] | None
    ) -> list[dict[str, str]]:
        """Every parent must already be known and unconflicted."""
        wanted: list[tuple[str, str, tuple[str, ...]]] = []
        locator = payload["locator"]
        if payload["type"].startswith("git_"):
            wanted.append(("repository", locator["repository"], ("repository",)))
        if payload["type"] == "archive_member":
            wanted.append(("container", locator["container"], (
                "acquired_artifact", "archive_member", "document_revision", "git_blob", "package_version",
            )))
        if within:
            wanted.append(("within", within["identity"], ("git_commit", "git_tree")))
        links = []
        for role, parent_id, types in wanted:
            parent = self.require(parent_id)
            if parent["payload"]["type"] not in types:
                raise ContractError("wrong_parent_type", role)
            if role == "container" and payload["revision"] != parent["payload"]["artifact"]["digest"]:
                raise ContractError("container_mismatch")
            if role in ("repository", "container") and parent["payload"]["owner"] != payload["owner"]:
                raise ContractError("owner_mismatch")
            if role == "within" and parent["payload"]["locator"] != locator:
                raise ContractError("container_mismatch")
            links.append(reference(role, parent))
        return links

    def _status(self, identity: Record, alias: str | None) -> tuple[str, Record | None]:
        subject, payload = identity["envelope"]["subject"]["id"], identity["payload"]
        known = self.ledger.head(IDENTITY, subject)
        if known and known["payload"] != payload:
            return "conflicting_metadata", None
        resolution = self._resolution(payload)
        settled = resolution is not None and resolution["payload"]["selected"] == subject
        same_name = self.ledger.find(IDENTITY, "coordinate", payload["coordinate"])
        if not settled and any(item["envelope"]["subject"]["id"] != subject for item in same_name):
            return "changed_bytes", None
        if not settled and self._siblings(payload) - {subject}:
            return "conflicting_metadata", None
        if alias:
            seen = self.ledger.find(OCCURRENCE, "alias", alias)
            if seen:
                # At equal times the later report wins.
                latest = max(reversed(seen), key=lambda item: item["payload"]["observed_at"])
                if latest["payload"]["identity"] != subject:
                    return "moved_ref", self.ledger.head(IDENTITY, latest["payload"]["identity"])
        return "consistent", None

    def require(self, identity: str, content: bytes | None = None) -> Record:
        """Return a known, unconflicted identity, checking bytes when given.

        Names, paths, URLs and tags are not accepted: only an identity id selects an object.
        """
        record = self._unconflicted(identity)
        # A conflict above an object reaches it, even if it was reported afterwards.
        locator = record["payload"]["locator"]
        while parent := locator.get("container") or locator.get("repository"):
            locator = self._unconflicted(parent)["payload"]["locator"]
        if content is not None:
            artifact = record["payload"]["artifact"]
            if artifact is None:
                raise ContractError("identity_has_no_bytes")
            if artifact != {"digest": sha256(content), "size": len(content)}:
                raise ContractError("artifact_mismatch")
        return record

    def _unconflicted(self, identity: str) -> Record:
        if not _ID.match(identity) or identity.startswith("source:occurrence:"):
            raise ContractError("not_an_identity")
        record = self.ledger.head(IDENTITY, identity)
        if record is None:
            raise ContractError("unknown_identity")
        verify_identity(record)
        if self.conflict(record["payload"])[1]:
            resolution = self._resolution(record["payload"])
            if resolution is None or resolution["payload"]["selected"] != identity:
                raise ContractError("source_conflict")
        return record

    # Conflicts and their resolution

    @staticmethod
    def conflict_id(payload: dict[str, Any]) -> str:
        """Subject of the one resolution that can settle a conflict about this object."""
        key = payload["locator"] if payload["type"] == "repository" else payload["coordinate"]
        return "source:resolution:" + _hash({"type": payload["type"], "conflict": key})

    def conflict(self, payload: dict[str, Any]) -> tuple[set[str], list[Record]]:
        """The identities that cannot all be right, and every report that shows it."""
        group = self._siblings(payload)
        return group, [
            entry for item in sorted(group) for entry in self.ledger.find(OCCURRENCE, "identity", item)
            if entry["payload"]["status"] in _CONFLICTS
        ]

    def _resolution(self, payload: dict[str, Any]) -> Record | None:
        """The resolution in force. Any report it does not cover makes it void."""
        if self.store is None:
            return None
        record = self.ledger.head(RESOLUTION, self.conflict_id(payload))
        if record is None or record["payload"]["status"] != "active":
            return None
        if any(map(self.store.is_revoked, (record["envelope"]["digest"], record["envelope"]["actor"]["id"]))):
            return None
        reports = {item["envelope"]["digest"] for item in self.conflict(payload)[1]}
        return record if reports <= set(record["payload"]["conflicts"]) else None

    def follows_resolution(self, identity: str, record: Record) -> bool:
        """Whether a record came after every settled conflict about this object or anything above it.

        A permission from before was given for an object that was still in doubt. The signed time
        alone does not show that: a resolution can be admitted long after it was signed.
        """
        parent: str | None = identity
        while parent:
            payload = self._unconflicted(parent)["payload"]
            resolution = self._resolution(payload)
            if resolution and not (
                record["envelope"]["created_at"] > resolution["envelope"]["created_at"]
                and self._position(record) > self._position(resolution)
            ):
                return False
            parent = payload["locator"].get("container") or payload["locator"].get("repository")
        return True

    def _position(self, record: Record) -> int:
        """Place in the append order, which nobody can choose."""
        row = self.ledger.db.execute(
            "SELECT seq FROM records WHERE digest = ?", (record["envelope"]["digest"],)
        ).fetchone()
        if row is None:
            raise ContractError("unknown_record")
        return int(row[0])

    def _siblings(self, payload: dict[str, Any]) -> set[str]:
        """Known identities that cannot all be right: one published name, or one repository."""
        found = self.ledger.find(IDENTITY, "coordinate", payload["coordinate"])
        if payload["type"] == "repository":
            # The host's id is permanent, so a second owner would mean a second set of rights.
            number = payload["locator"]["repository_id"]
            same_id = self.ledger.find(IDENTITY, "locator.repository_id", number)
            found += [item for item in same_id if item["payload"]["locator"] == payload["locator"]]
        return {item["envelope"]["subject"]["id"] for item in found}

    def duplicates(self, artifact_digest: str) -> list[Record]:
        """Every identity with these bytes. Each keeps its own owner; none is merged."""
        found = {
            entry["payload"]["identity"]
            for entry in self.ledger.find(OCCURRENCE, "artifact_digest", artifact_digest)
        }
        return [self.ledger.head(IDENTITY, item) for item in sorted(found)]  # type: ignore[misc]

    def occurrences(self, identity: str) -> list[Record]:
        return self.ledger.find(OCCURRENCE, "identity", identity)
