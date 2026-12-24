"""Signed statements kept in the governance store with their authenticator.

They are authenticated again on every use, so a key or person revoked later stops counting.
"""

from collections.abc import Mapping
from typing import Any

from fzkml_common import ContractError, Record
from trust_boundary import Authority, Principal

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviewer_auth (
  digest TEXT PRIMARY KEY, key_id TEXT NOT NULL, mac TEXT NOT NULL
) STRICT;
CREATE TRIGGER IF NOT EXISTS reviewer_auth_no_update BEFORE UPDATE ON reviewer_auth
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS reviewer_auth_no_delete BEFORE DELETE ON reviewer_auth
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""


class Statements:
    """``roles`` maps each accepted record kind to the role its speaker must hold."""

    def __init__(self, authority: Authority, roles: Mapping[str, str]) -> None:
        self.authority = authority
        self.store = authority.store
        self.roles = roles
        self.store.db.executescript(_SCHEMA)

    def open(self, statement: Any, kind: str, now: str) -> tuple[Principal, Record, dict[str, Any]]:
        speaker = self.authority.verify(statement, kind=kind, role=self.roles[kind], now=now)
        if speaker.plane != "governance":
            raise ContractError("speaker_outside_governance")
        record: Record = statement["record"]
        return speaker, record, record["payload"]

    def keep(self, statement: Any) -> Record:
        """Store the record with its authenticator. A caller's rollback must not undo it."""
        self.store.refuse_nested()
        record: Record = statement["record"]
        auth = statement["auth"]
        with self.store.transaction():
            self.store.records.append(record)
            self.store.db.execute(
                "INSERT OR IGNORE INTO reviewer_auth VALUES (?, ?, ?)",
                (record["envelope"]["digest"], auth["key_id"], auth["mac"]),
            )
        return record

    def authentic(self, record: Record, now: str) -> Principal:
        row = self.store.db.execute(
            "SELECT key_id, mac FROM reviewer_auth WHERE digest = ?", (record["envelope"]["digest"],)
        ).fetchone()
        if row is None:
            raise ContractError("unauthenticated")
        kind = record["envelope"]["kind"]
        return self.authority.verify(
            {"record": record, "auth": {"key_id": row[0], "mac": row[1]}},
            kind=kind, role=self.roles[kind], now=now,
        )
