"""Batches of historical rows and the logical history they add up to.

A row is identified by (namespace, table, key), never by its key alone: the
same short label is used by unrelated projects.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, canonical, sha256, verify

# Evaluator material is recognised by name and never opened. Matching is broad on purpose: a file
# skipped by mistake is reported, an opened answer cannot be closed again. Only the listed
# ordinary words, such as "resolution", are let through.
RESTRICTED = re.compile(
    r"answer|rubric|evaluator|heldout|holdout|(?<![a-z])h[eo]ld_out(?![a-z])"
    r"|(?<!re)(?<!dis)(?<!ab)solution|(?<!de)(?<!up)(?<!retro)grading"
)
TRANSPORT = re.compile(
    r"(?<![a-z])(?:connections?|connectivity|transport|ping|handshake|smoke)(?![a-z])"
)

ROW_DOMAIN = b"fzkml.recovery.row.v1\n"
BATCH_DOMAIN = b"fzkml.recovery.batch.v1\n"


def _plain(name: str) -> str:
    """Lower-case words joined by "_", whether the name used spaces, signs or capitals."""
    text = unicodedata.normalize("NFKC", name)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", text)
    return re.sub(r"[^a-z]+", "_", text.lower())


def screen(name: str) -> str:
    """Route a source by name before anything reads it."""
    plain = _plain(name)
    if RESTRICTED.search(plain):
        return "restricted"
    return "transport" if TRANSPORT.search(plain) else "research"


@dataclass(frozen=True)
class Row:
    key: str
    digest: str


@dataclass(frozen=True)
class Batch:
    namespace: str
    digest: str
    tables: dict[str, tuple[Row, ...]]
    excluded: dict[str, str]

    @property
    def size(self) -> int:
        return sum(len(rows) for rows in self.tables.values())


def row_digest(values: dict[str, Any]) -> str:
    return sha256(ROW_DOMAIN + canonical(values))


def batch_digest(namespace: str, tables: dict[str, tuple[Row, ...]]) -> str:
    """Independent of file order and row order, so a repacked archive is the same batch."""
    body = {name: sorted([r.key, r.digest] for r in rows) for name, rows in tables.items()}
    return sha256(BATCH_DOMAIN + canonical({"namespace": namespace, "tables": body}))


def read_batch(
    namespace: str,
    tables: dict[str, tuple[str, Iterable[dict[str, Any]]]],
    expected: dict[str, int] | None = None,
) -> Batch:
    """Build a batch from {table: (key column, rows)}.

    Restricted and transport tables are excluded before their rows are iterated.
    `expected` row counts turn a partial package into an error, not a small one.
    """
    if not namespace:
        raise ContractError("missing_namespace")
    kept: dict[str, tuple[Row, ...]] = {}
    excluded: dict[str, str] = {}
    for name, (column, rows) in sorted(tables.items()):
        route = screen(name)
        if route != "research":
            excluded[name] = route
            continue
        found = []
        for values in rows:
            key = values.get(column)
            if not isinstance(key, str) or not key.strip():
                raise ContractError("missing_row_key", name)
            found.append(Row(key.strip(), row_digest(values)))
        kept[name] = tuple(found)
    if expected is not None and expected != {name: len(rows) for name, rows in kept.items()}:
        raise ContractError("partial_batch")
    return Batch(namespace, batch_digest(namespace, kept), kept, excluded)


class History:
    """Logical rows seen so far. Conflicts are kept, never resolved by order."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], str] = {}
        self.batches: set[str] = set()
        self.conflicts: list[dict[str, str]] = []

    def absorb(self, batch: Batch, claimed_aliases: dict[str, str] | None = None) -> dict[str, int]:
        """Add a batch. `claimed_aliases` maps a key here to `namespace/key` elsewhere."""
        counts = {"new": 0, "duplicate": 0, "conflicting": 0}
        pending: dict[tuple[str, str, str], str] = {}
        for table, rows in sorted(batch.tables.items()):
            for row in rows:
                at = (batch.namespace, table, row.key)
                known = self.rows.get(at, pending.get(at))
                if known is None:
                    pending[at] = row.digest
                    counts["new"] += 1
                elif known == row.digest:
                    counts["duplicate"] += 1
                else:
                    counts["conflicting"] += 1
                    self._conflict("content_changed", at)
        for key, other in sorted((claimed_aliases or {}).items()):
            foreign, _, _ = other.partition("/")
            if foreign != batch.namespace:
                counts["conflicting"] += 1
                self._conflict("cross_project_alias", (batch.namespace, "alias", key))
        self.rows.update(pending)
        self.batches.add(batch.digest)
        return counts

    def save(self) -> dict[str, Any]:
        """The whole history as a ``recovery.history`` payload. Private: it holds row keys."""
        return {
            "schema_version": "1.0.0",
            "rows": [
                {"namespace": at[0], "table": at[1], "key": at[2], "digest": digest}
                for at, digest in sorted(self.rows.items())
            ],
            "batches": sorted(self.batches),
            "conflicts": sorted(self.conflicts, key=lambda row: sorted(row.items())),
        }

    @classmethod
    def load(cls, record: Any) -> "History":
        """Go on from a sealed history, for example after an interruption."""
        verify(record)
        if record["envelope"]["kind"] != "recovery.history":
            raise ContractError("wrong_record_kind")
        history, payload = cls(), record["payload"]
        for row in payload["rows"]:
            at = (row["namespace"], row["table"], row["key"])
            if at in history.rows:
                raise ContractError("row_repeated")
            history.rows[at] = row["digest"]
        history.batches = set(payload["batches"])
        history.conflicts = [dict(row) for row in payload["conflicts"]]
        return history

    def _conflict(self, code: str, at: tuple[str, str, str]) -> None:
        row = {"code": code, "namespace": at[0], "table": at[1], "key": at[2]}
        if row not in self.conflicts:
            self.conflicts.append(row)
