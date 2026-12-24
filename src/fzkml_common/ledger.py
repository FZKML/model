"""Append-only SQLite store of verified records with revision and epoch control."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .canonical import canonical
from .envelope import DEFAULT_READER, Reader, Record
from .errors import ContractError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  seq INTEGER PRIMARY KEY,
  digest TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  subject TEXT NOT NULL,
  revision INTEGER NOT NULL,
  policy_epoch INTEGER NOT NULL,
  body BLOB NOT NULL,
  UNIQUE (kind, subject, revision)
) STRICT;
CREATE TABLE IF NOT EXISTS epochs (
  epoch INTEGER PRIMARY KEY,
  reason TEXT NOT NULL
) STRICT;
CREATE TRIGGER IF NOT EXISTS records_no_update BEFORE UPDATE ON records
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS records_no_delete BEFORE DELETE ON records
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS epochs_no_update BEFORE UPDATE ON epochs
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS epochs_no_delete BEFORE DELETE ON epochs
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
INSERT OR IGNORE INTO epochs VALUES (0, 'initial');
"""


class Ledger:
    def __init__(self, path: str | Path = ":memory:", reader: Reader = DEFAULT_READER) -> None:
        # Autocommit mode: every transaction below is explicit.
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.executescript(_SCHEMA)
        self.reader = reader

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Take the write lock first, so checks and writes see one state. Nestable."""
        if self.db.in_transaction:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    @property
    def epoch(self) -> int:
        return int(self.db.execute("SELECT max(epoch) FROM epochs").fetchone()[0])

    def advance_epoch(self, reason: str) -> int:
        with self.transaction():
            following = self.epoch + 1
            self.db.execute("INSERT INTO epochs VALUES (?, ?)", (following, reason))
        return following

    def append(self, record: Record) -> bool:
        """Store a record. True if new, False if this exact record is already stored."""
        self.reader.verify(record)
        envelope = record["envelope"]
        with self.transaction():
            if self.db.execute(
                "SELECT 1 FROM records WHERE digest = ?", (envelope["digest"],)
            ).fetchone():
                return False
            if envelope["policy_epoch"] < self.epoch:
                raise ContractError("stale_policy_epoch")
            if envelope["policy_epoch"] > self.epoch:
                raise ContractError("future_policy_epoch")
            head = self.head(envelope["kind"], envelope["subject"]["id"])
            current = head["envelope"]["revision"] if head else 0
            if envelope["revision"] <= current:
                raise ContractError("stale_revision")
            if envelope["revision"] != current + 1:
                raise ContractError("revision_gap")
            if head and not any(
                item["role"] == "supersedes" and item["digest"] == head["envelope"]["digest"]
                for item in envelope["inputs"]
            ):
                raise ContractError("broken_lineage")
            self.db.execute(
                "INSERT INTO records (digest, kind, subject, revision, policy_epoch, body)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    envelope["digest"],
                    envelope["kind"],
                    envelope["subject"]["id"],
                    envelope["revision"],
                    envelope["policy_epoch"],
                    canonical(record),
                ),
            )
        return True

    def head(self, kind: str, subject: str) -> Record | None:
        """Latest revision, verified again on every read."""
        row = self.db.execute(
            "SELECT body FROM records WHERE kind = ? AND subject = ? ORDER BY revision DESC LIMIT 1",
            (kind, subject),
        ).fetchone()
        return self.reader.load(row[0]) if row else None

    def get(self, digest: str) -> Record | None:
        row = self.db.execute("SELECT body FROM records WHERE digest = ?", (digest,)).fetchone()
        return self.reader.load(row[0]) if row else None

    def history(self, kind: str, subject: str | None = None) -> list[Record]:
        """Records of one kind in append order."""
        rows = self.db.execute(
            "SELECT body FROM records WHERE kind = ?1 AND (?2 IS NULL OR subject = ?2) ORDER BY seq",
            (kind, subject),
        ).fetchall()
        return [self.reader.load(row[0]) for row in rows]

    def count(self, kind: str) -> int:
        return int(self.db.execute("SELECT count(*) FROM records WHERE kind = ?", (kind,)).fetchone()[0])

    def find(self, kind: str, field: str, value: str) -> list[Record]:
        """Records whose top-level payload ``field`` equals ``value``, in append order."""
        rows = self.db.execute(
            "SELECT body FROM records WHERE kind = ?"
            " AND json_extract(CAST(body AS TEXT), '$.payload.' || ?) = ? ORDER BY seq",
            (kind, field, value),
        ).fetchall()
        return [self.reader.load(row[0]) for row in rows]

    def require_current(self, record: Record) -> None:
        """Refuse a record that is absent, superseded or from another policy epoch."""
        self.reader.verify(record)
        envelope = record["envelope"]
        head = self.head(envelope["kind"], envelope["subject"]["id"])
        if head is None:
            raise ContractError("unknown_record")
        if head["envelope"]["digest"] != envelope["digest"]:
            raise ContractError("stale_revision")
        if envelope["policy_epoch"] != self.epoch:
            raise ContractError("stale_policy_epoch")
