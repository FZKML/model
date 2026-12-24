"""Governance state kept apart from the record ledger.

Restoring an old ledger must not bring back revoked principals, spent
capabilities or an earlier policy epoch, so those facts live here.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fzkml_common import ContractError, Ledger

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
  seq INTEGER PRIMARY KEY,
  fact TEXT NOT NULL CHECK (fact IN ('epoch', 'revoked', 'spent', 'stop', 'resume')),
  value TEXT NOT NULL,
  UNIQUE (fact, value)
) STRICT;
CREATE TRIGGER IF NOT EXISTS facts_no_update BEFORE UPDATE ON facts
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS facts_no_delete BEFORE DELETE ON facts
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""


class GovernanceStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Take the write lock. Nestable. Take this lock before any ledger lock."""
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

    def _add(self, fact: str, value: str) -> bool:
        done = self.db.execute("INSERT OR IGNORE INTO facts (fact, value) VALUES (?, ?)", (fact, value))
        return done.rowcount == 1

    def _has(self, fact: str, value: str) -> bool:
        return bool(
            self.db.execute("SELECT 1 FROM facts WHERE fact = ? AND value = ?", (fact, value)).fetchone()
        )

    @property
    def epoch(self) -> int:
        row = self.db.execute(
            "SELECT coalesce(max(CAST(value AS INTEGER)), 0) FROM facts WHERE fact = 'epoch'"
        ).fetchone()
        return int(row[0])

    def advance_epoch(self, ledger: Ledger, reason: str) -> int:
        """Raise the floor here first. A crash in between leaves the gate closed."""
        with self.transaction():
            following = max(self.epoch, ledger.epoch) + 1
            self._add("epoch", str(following))
        self.synchronize(ledger, reason)
        return following

    def synchronize(self, ledger: Ledger, reason: str) -> None:
        while ledger.epoch < self.epoch:
            ledger.advance_epoch(reason)

    def revoke(self, item: str) -> None:
        """Revoke a principal, key or record digest. There is no undo: issue a new one."""
        self._add("revoked", item)

    def is_revoked(self, item: str) -> bool:
        return self._has("revoked", item)

    def spend(self, digest: str) -> None:
        """Record single use. Only one concurrent caller can succeed."""
        if not self._add("spent", digest):
            raise ContractError("capability_replayed")

    def stop(self, incident: str) -> None:
        self._add("stop", incident)

    def resume(self, incident: str) -> None:
        if not self._has("stop", incident):
            raise ContractError("unknown_incident")
        self._add("resume", incident)

    @property
    def stopped(self) -> bool:
        return bool(self.db.execute(
            "SELECT 1 FROM facts AS s WHERE s.fact = 'stop' AND NOT EXISTS"
            " (SELECT 1 FROM facts AS r WHERE r.fact = 'resume' AND r.value = s.value)"
        ).fetchone())
