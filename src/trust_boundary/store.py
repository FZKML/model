"""Governance state kept apart from the product ledger.

Restoring an old product ledger must not bring back anything that has been taken
away. So whatever can deny lives here: revocations, spent capabilities, stops, the
policy epoch, and in ``records`` the grants, conflicts, incidents and lifecycle states
of later modules.
"""

import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from fzkml_common import ContractError, Ledger, canonical, loads
from fzkml_common.ledger import connect, refuse_nested, transaction

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
  seq INTEGER PRIMARY KEY,
  fact TEXT NOT NULL CHECK (fact IN ('instance', 'revoked', 'spent', 'stop', 'resume', 'controller')),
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
        self.db = connect(path)
        self.db.executescript(_SCHEMA)
        self.records = Ledger(self.db)
        with self.transaction():
            if not self._values("instance"):
                self._add("instance", uuid.uuid4().hex)

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Take the write lock. Nestable. Take this lock before any product ledger lock."""
        with transaction(self.db):
            yield

    def refuse_nested(self) -> None:
        """Call before a write that must last: an outer transaction could undo it."""
        refuse_nested(self.db)

    def _add(self, fact: str, value: str) -> bool:
        done = self.db.execute("INSERT OR IGNORE INTO facts (fact, value) VALUES (?, ?)", (fact, value))
        return done.rowcount == 1

    def _has(self, fact: str, value: str) -> bool:
        return bool(
            self.db.execute("SELECT 1 FROM facts WHERE fact = ? AND value = ?", (fact, value)).fetchone()
        )

    def _values(self, fact: str) -> list[str]:
        rows = self.db.execute("SELECT value FROM facts WHERE fact = ? ORDER BY seq", (fact,))
        return [str(row[0]) for row in rows]

    @property
    def instance(self) -> str:
        """Random name of this store, so files can be matched to it."""
        return self._values("instance")[0]

    @property
    def epoch(self) -> int:
        return self.records.epoch

    def advance_epoch(self, ledger: Ledger, reason: str) -> int:
        """Raise the epoch here first. A crash in between leaves the gate closed."""
        self.refuse_nested()
        with self.transaction():
            following = self.raise_epoch(ledger, reason)
        self.synchronize(ledger, reason)
        return following

    def raise_epoch(self, ledger: Ledger, reason: str) -> int:
        """First half of advance_epoch, for use inside a larger governance transaction."""
        return self.records.raise_epoch(max(self.epoch, ledger.epoch) + 1, reason)

    def synchronize(self, ledger: Ledger, reason: str) -> None:
        ledger.raise_epoch(self.epoch, reason)

    def revoke(self, item: str) -> None:
        """Revoke a principal, key or record digest. There is no undo: issue a new one."""
        self.refuse_nested()
        self.mark_revoked(item)

    def mark_revoked(self, item: str) -> None:
        self._add("revoked", item)

    def is_revoked(self, item: str) -> bool:
        return self._has("revoked", item)

    def remember_controller(self, principal: str, controller: str) -> None:
        """Kept for good, so leaving a principal out later does not hide who was behind it."""
        fact = canonical([principal, controller]).decode()
        if not self._has("controller", fact):
            self.refuse_nested()
            self._add("controller", fact)

    def controllers(self, principals: Iterable[str]) -> set[str]:
        """Everyone ever enrolled as the controller of any of these principals."""
        wanted = set(principals)
        pairs = (loads(item.encode()) for item in self._values("controller"))
        return {controller for principal, controller in pairs if principal in wanted}

    def spend(self, digest: str) -> None:
        """Record single use. Only one concurrent caller can succeed."""
        if not self._add("spent", digest):
            raise ContractError("capability_replayed")

    def _open_stops(self) -> set[str]:
        return set(self._values("stop")) - set(self._values("resume"))

    def stop(self, incident: str) -> None:
        self.refuse_nested()
        with self.transaction():
            self.mark_stopped(incident)

    def mark_stopped(self, incident: str) -> None:
        """Each stop is numbered, so resuming one never cancels a later one."""
        if not any(item.split(" ", 1)[1] == incident for item in self._open_stops()):
            self._add("stop", f"{len(self._values('stop')) + 1} {incident}")

    def mark_resumed(self, incident: str) -> None:
        for item in self._open_stops():
            if item.split(" ", 1)[1] == incident:
                self._add("resume", item)

    @property
    def stopped(self) -> bool:
        return bool(self._open_stops())
