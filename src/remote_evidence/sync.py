"""Copy evidence out, forget it for good, and bring it back without bringing back permission.

The local ledger is complete without any of this. What must stay forgotten, and which checkpoint is the
newest, is decided by the local governance store and never by the remote side.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, load, parse_time, seal, sha256, verify
from fzkml_common.ledger import refuse_nested
from trust_boundary import GovernanceStore
from trust_boundary.labels import CLASSES

from .keys import KeyRing
from .mock import Cloud

CHECKPOINT, PART, TOMBSTONE, RECOVERY = (
    f"sync.{name}" for name in ("checkpoint", "part", "tombstone", "recovery")
)
REFUSALS = ("forgotten", "object_missing", "object_corrupt", "key_missing")
PART_ITEMS = 1000
MAX_DATA_CLASS = "internal"
_SUBJECT = "sync:checkpoint"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_objects (
  record TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, sealed_digest TEXT NOT NULL,
  size INTEGER NOT NULL, created_at TEXT NOT NULL, stored INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE TABLE IF NOT EXISTS sync_restored (
  id INTEGER PRIMARY KEY CHECK (id = 1), checkpoint TEXT NOT NULL, revision INTEGER NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS sync_lineage (
  item TEXT NOT NULL, above TEXT NOT NULL, PRIMARY KEY (item, above)
) STRICT;
"""
_TAINT = ("revoked", "withdrawn")


@dataclass(frozen=True)
class Checkpoint:
    """Keep both with the copies. Keep the digest of ``record``, the anchor, somewhere else."""

    record: Record
    parts: tuple[Record, ...]

    @property
    def anchor(self) -> str:
        return str(self.record["envelope"]["digest"])


@dataclass(frozen=True)
class Recovery:
    report: Record
    records: Mapping[str, Record] = field(default_factory=dict)
    """Verified records, kept apart from the live ledger."""
    refused: Mapping[str, str] = field(default_factory=dict)
    """Every record that did not come back, with the reason. The report only counts them."""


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
        # A key ring forgets what it destroyed when the process ends. The tombstones do not.
        for item in store.records.history(TOMBSTONE):
            keys.destroy(keys.name(item["payload"]["record"]))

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
            if self.withdrawn(digest):
                raise ContractError("forgotten")
            sealed = self.keys.seal(name, canonical(record))
            self.store.db.execute(
                "INSERT OR IGNORE INTO sync_objects (record, name, sealed_digest, size, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (digest, name, sha256(sealed), len(sealed), record["envelope"]["created_at"]),
            )
        self.cloud.queue.send(name)
        return "queued"

    def deliver(self) -> int:
        """Handle every waiting message once. Returns how many objects are now stored."""
        if self.cloud is None:
            return 0
        done = 0
        for message in self.cloud.queue.receive():
            try:
                row = self.store.db.execute(
                    "SELECT record FROM sync_objects WHERE name = ?", (message.name,)
                ).fetchone()
                record = self.ledger.get(row[0]) if row else None
                if record is None or self.withdrawn(row[0]):
                    continue  # Forgotten while waiting. There is nothing left to send.
                sealed = self.keys.seal(message.name, canonical(record))
                signature = self.cloud.ingest.sign(self.cloud.secret, message.name, sealed)
                self.cloud.ingest.put(message.name, sealed, signature)
                with self.store.transaction():
                    self.store.db.execute(
                        "UPDATE sync_objects SET stored = 1 WHERE name = ?", (message.name,)
                    )
            except Exception:  # One bad message must not lose the others of its batch.
                self.cloud.queue.retry(message)
                continue
            done += 1
        return done

    def checkpoint(self, now: str) -> Checkpoint:
        """Record what is stored remotely, and everything that must not come back."""
        with self.store.transaction():
            rows = self.store.db.execute(
                "SELECT name, record, sealed_digest, size, created_at FROM sync_objects"
                " WHERE stored = 1 ORDER BY name"
            ).fetchall()
            gone = self._all_forgotten()
            gone |= {row[1] for row in rows if self.withdrawn(row[1])}
            tainted = sorted(item for item in gone if self._tainted(item))
            columns = ("name", "record", "sealed_digest", "size", "created_at")
            objects = [dict(zip(columns, row, strict=True)) for row in rows if row[1] not in gone]
            lineage = self._lineage([item["record"] for item in objects])
            chunks = (_chunks(objects), _chunks(sorted(gone)), _chunks(tainted), _chunks(lineage))
            parts = tuple(
                self._governance(PART, f"sync:part:{number}", {
                    "schema_version": "1.1.0", "objects": list(some), "forgotten": list(others),
                    "withdrawn": list(taints), "lineage": list(edges),
                }, now)
                for number, (some, others, taints, edges) in enumerate(zip_longest(*chunks, fillvalue=()), 1)
            )
            return Checkpoint(self._governance(CHECKPOINT, _SUBJECT, {
                "instance": self.store.instance, "parts": [item["envelope"]["digest"] for item in parts],
            }, now), parts)

    # Forgetting

    def forgotten(self, digest: str) -> bool:
        """Also true for a record that governance revoked."""
        return self.store.is_revoked(digest) or (
            self.store.records.head(TOMBSTONE, f"sync:tombstone:{digest}") is not None
        )

    def withdrawn(self, digest: str, fetched: Mapping[str, Record] | None = None) -> bool:
        """Forgotten, or made from something that was revoked or withdrawn, at any distance.

        Follows the inputs of each record through ``fetched`` and the local ledger, and where a record is
        absent through the lineage that a checkpoint brought. Something that only reached the end of its
        retention does not take what was made from it along.
        """
        return self.forgotten(digest) or self._tainted(digest, fetched)

    def _tainted(self, digest: str, fetched: Mapping[str, Record] | None = None) -> bool:
        if self._taints(digest):
            return True
        seen, todo, absent = {digest}, [digest], []
        while todo:
            item = todo.pop()
            record = (fetched or {}).get(item) or self.ledger.get(item)
            if record is None:
                absent.append(self.keys.name(item))
                continue
            envelope = record["envelope"]
            if self.store.is_revoked(envelope["subject"]["id"]):
                return True
            for link in envelope["inputs"]:
                if self.store.is_revoked(link["id"]) or self._taints(link["digest"]):
                    return True
                if link["digest"] not in seen:
                    seen.add(link["digest"])
                    todo.append(link["digest"])
        above = self._above(absent)
        if not above:
            return False
        revoked = self.store.db.execute("SELECT value FROM facts WHERE fact = 'revoked'").fetchall()
        buried = {item["payload"]["record"] for item in self.store.records.history(TOMBSTONE)}
        bad = [str(row[0]) for row in revoked] + [item for item in buried if self._taints(item)]
        return not above.isdisjoint(map(self.keys.name, bad))

    def _above(self, names: Sequence[str]) -> set[str]:
        """Everything the stored lineage puts above these names. Ids and digests are both named by key."""
        found: set[str] = set()
        todo = list(names)
        while todo:
            for row in self.store.db.execute("SELECT above FROM sync_lineage WHERE item = ?", (todo.pop(),)):
                if row[0] not in found:
                    found.add(row[0])
                    todo.append(row[0])
        return found

    def _lineage(self, digests: Sequence[str]) -> list[dict[str, str]]:
        """What a machine without these records needs to know, to carry a later withdrawal to them."""
        edges: set[tuple[str, str]] = set()
        seen, todo, absent = set(digests), list(digests), []
        while todo:
            item = todo.pop()
            name, record = self.keys.name(item), self.ledger.get(item)
            if record is None:
                absent.append(name)
                continue
            edges.add((name, self.keys.name(record["envelope"]["subject"]["id"])))
            for link in record["envelope"]["inputs"]:
                edges |= {(name, self.keys.name(link[key])) for key in ("id", "digest")}
                if link["digest"] not in seen:
                    seen.add(link["digest"])
                    todo.append(link["digest"])
        for name in {*absent, *self._above(absent)}:
            rows = self.store.db.execute("SELECT above FROM sync_lineage WHERE item = ?", (name,))
            edges |= {(name, str(row[0])) for row in rows}
        return [{"item": item, "above": above} for item, above in sorted(edges)]

    def _taints(self, digest: str) -> bool:
        buried = self.store.records.head(TOMBSTONE, f"sync:tombstone:{digest}")
        return self.store.is_revoked(digest) or (
            buried is not None and buried["payload"]["reason"] in _TAINT
        )

    def _all_forgotten(self) -> set[str]:
        # Principals and keys are revoked in the same place. Only record digests belong here.
        revoked = self.store.db.execute(
            "SELECT value FROM facts WHERE fact = 'revoked' AND value GLOB 'sha256:*'"
        )
        buried = {item["payload"]["record"] for item in self.store.records.history(TOMBSTONE)}
        return buried | {str(row[0]) for row in revoked}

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
        elif reason in _TAINT and previous["payload"]["reason"] not in _TAINT:
            # Its retention had ended, which took nothing along. This does.
            previous = self._governance(TOMBSTONE, subject, {
                "record": digest, "reason": reason, "remote": previous["payload"]["remote"],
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

    def due(self, now: str, days: int) -> dict[str, str]:
        """Copies to forget now, with the reason.

        Revoked, made from something revoked or withdrawn, older than ``days``, or not deleted yet.
        """
        limit = parse_time(now).timestamp() - days * 86400
        found = {}
        for item in self.store.records.history(TOMBSTONE):
            digest, subject = item["payload"]["record"], item["envelope"]["subject"]["id"]
            latest = self.store.records.head(TOMBSTONE, subject)
            if latest and latest["payload"]["remote"] == "PENDING":
                found[digest] = str(latest["payload"]["reason"])
        for digest, created in self.store.db.execute("SELECT record, created_at FROM sync_objects").fetchall():
            if self.store.records.head(TOMBSTONE, f"sync:tombstone:{digest}") is None:
                if self.store.is_revoked(digest):
                    found[digest] = "revoked"
                elif self.withdrawn(digest):
                    found[digest] = "withdrawn"
                elif parse_time(created).timestamp() < limit:
                    found[digest] = "expired"
        return found

    # Back

    def restore(self, saved: Checkpoint, now: str, *, anchor: str | None = None) -> Recovery:
        """Fetch and check every object of the newest checkpoint.

        On a new machine the governance store knows no checkpoint. Then ``anchor``, the digest kept
        elsewhere, must name it. What was forgotten is taken over before anything is fetched, and
        policy moves past the epoch of the checkpoint. No restored record enters the live ledger.
        """
        checkpoint = saved.record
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
            last = self.store.db.execute("SELECT checkpoint, revision FROM sync_restored").fetchone()
            revision = checkpoint["envelope"]["revision"]
            if head is None and last and tuple(last) != (digest, revision) and revision <= last[1]:
                raise ContractError("stale_checkpoint")
            if newest != digest or (anchor is not None and anchor != digest):
                raise ContractError("stale_checkpoint")
            for part in saved.parts:
                verify(part)
            if [item["envelope"]["digest"] for item in saved.parts] != checkpoint["payload"]["parts"]:
                raise ContractError("part_missing")
        except ContractError as error:
            return Recovery(self._report("REFUSED", error.code, digest, 0, {}, 0, now))
        objects = [item for part in saved.parts for item in part["payload"]["objects"]]
        self._take_over(
            objects, saved.parts,
            None if head else checkpoint["envelope"]["policy_epoch"] + 1, now,
        )
        if head is None:
            with self.store.transaction():
                self.store.db.execute(
                    "INSERT OR REPLACE INTO sync_restored VALUES (1, ?, ?)",
                    (digest, checkpoint["envelope"]["revision"]),
                )
        records: dict[str, Record] = {}
        refused: dict[str, str] = {}
        repaired = 0
        for item in objects:
            try:
                if self.forgotten(item["record"]):
                    raise ContractError("forgotten")
                records[item["record"]] = self._fetch(item)
            except ContractError as error:
                refused[item["record"]] = error.code
        fetched = dict(records)
        for item in objects:
            if item["record"] not in records:
                continue
            if self.withdrawn(item["record"], fetched):
                del records[item["record"]]
                refused[item["record"]] = "forgotten"
                continue
            # The checkpoint is authoritative, so a hole in the remote index can be filled from it.
            if self.cloud.index.rows.get(item["name"]) != item["sealed_digest"]:
                self.cloud.index.rows[item["name"]] = item["sealed_digest"]
                repaired += 1
        # Something forgotten is not a loss.
        lost = any(reason != "forgotten" for reason in refused.values())
        report = self._report(
            "PARTIAL" if lost else "COMPLETE", "objects_lost" if lost else "all_objects_verified",
            digest, len(records), refused, repaired, now,
        )
        return Recovery(report, records, refused)

    def _take_over(
        self, objects: Sequence[dict[str, Any]], parts: Sequence[Record], epoch: int | None, now: str
    ) -> None:
        forgotten = [item for part in parts for item in part["payload"]["forgotten"]]
        # A part of version 1.0.0 does not say why something was forgotten, so the stricter reason counts.
        tainted = {
            item for part in parts
            for item in part["payload"].get("withdrawn", part["payload"]["forgotten"])
        }
        with self.store.transaction():
            if epoch is not None:
                # Policy may have moved on after the checkpoint, so nothing from before it counts.
                self.store.records.raise_epoch(epoch, "recovery")
            self.store.db.executemany(
                "INSERT OR IGNORE INTO sync_objects VALUES (:record, :name, :sealed_digest, :size, :created_at, 1)",
                objects,
            )
            self.store.db.executemany(
                "INSERT OR IGNORE INTO sync_lineage VALUES (:item, :above)",
                [edge for part in parts for edge in part["payload"].get("lineage", ())],
            )
            for digest in forgotten:
                subject = f"sync:tombstone:{digest}"
                known = self.store.records.head(TOMBSTONE, subject)
                reason = "withdrawn" if digest in tainted else "recovered"
                if known is None or (reason in _TAINT and known["payload"]["reason"] not in _TAINT):
                    # The object may still exist, so deleting it is due again.
                    self._governance(TOMBSTONE, subject, {
                        "record": digest, "reason": reason, "remote": "PENDING",
                    }, now)
        for digest in forgotten:
            self.keys.destroy(self.keys.name(digest))
        self.store.synchronize(self.ledger, "recovery")

    def _fetch(self, item: dict[str, Any]) -> Record:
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
        self, status: str, reason: str, checkpoint: str | None, restored: int,
        refused: Mapping[str, str], repaired: int, now: str,
    ) -> Record:
        with self.ledger.transaction():
            record = seal(
                kind=RECOVERY, subject_id=f"sync:recovery:{self.ledger.count(RECOVERY) + 1}",
                payload={
                    "schema_version": "1.0.0", "status": status, "reason": reason, "checkpoint": checkpoint,
                    "restored": restored, "index_repaired": repaired,
                    "refused": {code: list(refused.values()).count(code) for code in REFUSALS},
                },
                purpose="evidence", actor={"id": "governance:sync", "role": "sync"},
                policy_epoch=self.ledger.epoch, created_at=now,
                outcome={"REFUSED": "DENY", "PARTIAL": "FAIL"}.get(status, "NOT_APPLICABLE"),
                reasons=[reason], invalidated_by=["newer_checkpoint", "tombstone_added"],
            )
            self.ledger.append(record)
        return record


def _chunks(items: Sequence[Any]) -> list[Sequence[Any]]:
    return [items[start : start + PART_ITEMS] for start in range(0, len(items), PART_ITEMS)]
