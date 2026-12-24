"""Copy evidence out, forget it for good, and bring it back without bringing back permission.

The local ledger is complete without any of this. What must stay forgotten, and which checkpoint is the
newest, is decided by the local governance store and never by the remote side.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from fzkml_common import ContractError, Ledger, Record, canonical, load, parse_time, seal, sha256, verify
from fzkml_common.ledger import refuse_nested
from trust_boundary import GovernanceStore
from trust_boundary.labels import CLASSES

from .keys import KeyRing
from .mock import Cloud

CHECKPOINT, TOMBSTONE, RECOVERY = (f"sync.{name}" for name in ("checkpoint", "tombstone", "recovery"))
MAX_DATA_CLASS = "internal"
_SUBJECT = "sync:checkpoint"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_objects (
  record TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, sealed_digest TEXT NOT NULL,
  size INTEGER NOT NULL, stored INTEGER NOT NULL DEFAULT 0
) STRICT;
"""


@dataclass(frozen=True)
class Recovery:
    report: Record
    records: Mapping[str, Record] = field(default_factory=dict)
    """Verified records, kept apart from the live ledger."""


class Sync:
    def __init__(
        self, store: GovernanceStore, ledger: Ledger, keys: KeyRing, cloud: Cloud | None = None
    ) -> None:
        """``cloud=None`` is the normal case: everything local works and nothing is copied."""
        if cloud is not None and cloud.boundary != "mock":
            raise ContractError("network_disabled")
        self.store = store
        self.ledger = ledger
        self.keys = keys
        self.cloud = cloud
        store.db.executescript(_SCHEMA)

    # Out

    def push(self, digest: str, data_class: str) -> str:
        """Queue one stored record. Says ``disabled`` without a cloud, and changes nothing then."""
        if self.cloud is None:
            return "disabled"
        self.store.refuse_nested()
        if data_class not in CLASSES or CLASSES.index(data_class) > CLASSES.index(MAX_DATA_CLASS):
            raise ContractError("data_class_exceeded")
        record = self.ledger.get(digest)
        if record is None:
            raise ContractError("unknown_record")
        name = self.keys.name(digest)
        with self.store.transaction():
            if self.forgotten(digest):
                raise ContractError("forgotten")
            sealed = self.keys.seal(name, canonical(record))
            self.store.db.execute(
                "INSERT OR IGNORE INTO sync_objects (record, name, sealed_digest, size) VALUES (?, ?, ?, ?)",
                (digest, name, sha256(sealed), len(sealed)),
            )
        self.cloud.queue.send(name)
        return "queued"

    def deliver(self) -> int:
        """Handle every waiting message once. Returns how many objects are now stored."""
        if self.cloud is None:
            return 0
        done = 0
        for message in self.cloud.queue.receive():
            row = self.store.db.execute(
                "SELECT record FROM sync_objects WHERE name = ?", (message.name,)
            ).fetchone()
            record = self.ledger.get(row[0]) if row else None
            if record is None or self.forgotten(row[0]):
                continue  # Forgotten while waiting. There is nothing left to send.
            try:
                sealed = self.keys.seal(message.name, canonical(record))
                signature = self.cloud.ingest.sign(self.cloud.secret, message.name, sealed)
                self.cloud.ingest.put(message.name, sealed, signature)
            except (ContractError, OSError):
                self.cloud.queue.retry(message)
                continue
            with self.store.transaction():
                self.store.db.execute("UPDATE sync_objects SET stored = 1 WHERE name = ?", (message.name,))
            done += 1
        return done

    def checkpoint(self, now: str) -> Record:
        """Record what is stored remotely. Keep the digest somewhere that survives this machine."""
        with self.store.transaction():
            rows = self.store.db.execute(
                "SELECT name, record, sealed_digest, size FROM sync_objects WHERE stored = 1 ORDER BY name"
            ).fetchall()
            gone = self._all_forgotten()
            return self._governance(CHECKPOINT, _SUBJECT, {
                "instance": self.store.instance,
                "objects": [
                    {"name": name, "record": record, "sealed_digest": digest, "size": size}
                    for name, record, digest, size in rows if record not in gone
                ],
                "forgotten": sorted(gone),
            }, now)

    # Forgetting

    def forgotten(self, digest: str) -> bool:
        return self.store.records.head(TOMBSTONE, f"sync:tombstone:{digest}") is not None

    def _all_forgotten(self) -> set[str]:
        return {item["payload"]["record"] for item in self.store.records.history(TOMBSTONE)}

    def forget(self, digest: str, reason: str, now: str) -> Record:
        """Remove the remote copy for good. Safe to repeat until ``remote`` is no longer PENDING.

        First the tombstone, then the key, then the object. A crash in between leaves something that is
        unreadable or refused, never something that can return.
        """
        self.store.refuse_nested()
        name, subject = self.keys.name(digest), f"sync:tombstone:{digest}"
        sent = self.store.db.execute("SELECT 1 FROM sync_objects WHERE record = ?", (digest,)).fetchone()
        previous = self.store.records.head(TOMBSTONE, subject)
        if previous is None:
            previous = self._governance(TOMBSTONE, subject, {
                "record": digest, "reason": reason, "remote": "PENDING" if sent else "NEVER_SENT",
            }, now)
        self.keys.destroy(name)
        if previous["payload"]["remote"] != "PENDING" or self.cloud is None:
            return previous
        self.cloud.index.rows.pop(name, None)
        if not self.cloud.bucket.delete(name):
            return previous
        return self._governance(TOMBSTONE, subject, {
            "record": digest, "reason": previous["payload"]["reason"], "remote": "DELETED",
        }, now)

    def expired(self, now: str, days: int) -> list[str]:
        """Copied records older than ``days`` that are not forgotten yet."""
        limit = parse_time(now).timestamp() - days * 86400
        found = []
        for (digest,) in self.store.db.execute("SELECT record FROM sync_objects ORDER BY record").fetchall():
            record = self.ledger.get(digest)
            if record and not self.forgotten(digest):
                if parse_time(record["envelope"]["created_at"]).timestamp() < limit:
                    found.append(digest)
        return found

    # Back

    def restore(self, checkpoint: Record, now: str, *, anchor: str | None = None) -> Recovery:
        """Fetch and check every object of the newest checkpoint.

        On a new machine the governance store knows no checkpoint. Then ``anchor``, the digest kept
        elsewhere, must name it. Nothing is added to the live ledger.
        """
        self.store.refuse_nested()
        refuse_nested(self.ledger.db)
        digest: str | None = None
        try:
            verify(checkpoint)
            if checkpoint["envelope"]["kind"] != CHECKPOINT:
                raise ContractError("wrong_record_kind")
            digest = checkpoint["envelope"]["digest"]
            if self.cloud is None:
                raise ContractError("disabled")
            if self.store.stopped:
                raise ContractError("stopped")
            head = self.store.records.head(CHECKPOINT, _SUBJECT)
            newest = head["envelope"]["digest"] if head else anchor
            if newest is None:
                raise ContractError("anchor_missing")
            if newest != digest or (anchor is not None and anchor != digest):
                raise ContractError("stale_checkpoint")
        except ContractError as error:
            return Recovery(self._report("REFUSED", error.code, digest, [], [], 0, now))
        gone = self._all_forgotten() | set(checkpoint["payload"]["forgotten"])
        records: dict[str, Record] = {}
        refused, repaired = [], 0
        for item in checkpoint["payload"]["objects"]:
            try:
                if item["record"] in gone or self.store.is_revoked(item["record"]):
                    raise ContractError("forgotten")
                records[item["record"]] = self._fetch(item)
            except ContractError as error:
                refused.append({"record": item["record"], "reason": error.code})
                continue
            # The checkpoint is authoritative, so a hole in the remote index can be filled from it.
            if self.cloud.index.rows.get(item["name"]) != item["sealed_digest"]:
                self.cloud.index.rows[item["name"]] = item["sealed_digest"]
                repaired += 1
        # Something forgotten is not a loss.
        lost = any(item["reason"] != "forgotten" for item in refused)
        report = self._report(
            "PARTIAL" if lost else "COMPLETE", "objects_lost" if lost else "all_objects_verified",
            digest, sorted(records), refused, repaired, now,
        )
        return Recovery(report, records)

    def _fetch(self, item: dict[str, str]) -> Record:
        assert self.cloud is not None
        sealed = self.cloud.bucket.objects.get(item["name"])
        if sealed is None:
            raise ContractError("object_missing")
        if self.keys.name(item["record"]) != item["name"]:
            raise ContractError("key_missing")
        if sha256(sealed) != item["sealed_digest"]:
            raise ContractError("object_corrupt")
        data = self.keys.open(item["name"], sealed)
        try:
            record = load(data)
        except ContractError:
            raise ContractError("object_corrupt") from None
        if record["envelope"]["digest"] != item["record"]:
            raise ContractError("object_corrupt")
        return record

    # Records

    def _governance(self, kind: str, subject: str, payload: dict[str, object], now: str) -> Record:
        record = seal(
            kind=kind, subject_id=subject, payload={"schema_version": "1.0.0", **payload},
            purpose="governance", actor={"id": "governance:sync", "role": "sync"},
            policy_epoch=self.store.epoch, created_at=now,
            previous=self.store.records.head(kind, subject),
        )
        self.store.records.append(record)
        return record

    def _report(
        self, status: str, reason: str, checkpoint: str | None, restored: list[str],
        refused: list[dict[str, str]], repaired: int, now: str,
    ) -> Record:
        with self.ledger.transaction():
            record = seal(
                kind=RECOVERY, subject_id=f"sync:recovery:{self.ledger.count(RECOVERY) + 1}",
                payload={
                    "schema_version": "1.0.0", "status": status, "reason": reason, "checkpoint": checkpoint,
                    "restored": restored, "refused": refused, "index_repaired": repaired,
                },
                purpose="evidence", actor={"id": "governance:sync", "role": "sync"},
                policy_epoch=self.ledger.epoch, created_at=now,
                outcome={"REFUSED": "DENY", "PARTIAL": "FAIL"}.get(status, "NOT_APPLICABLE"),
                reasons=[reason], invalidated_by=["newer_checkpoint", "tombstone_added"],
            )
            self.ledger.append(record)
        return record
