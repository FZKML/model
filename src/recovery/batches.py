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
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
BATCH_REASONS = ("source_withdrawn", "rights_withdrawn", "superseded", "wrong_source")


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
    if not namespace.strip():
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
        self.sources: dict[str, dict[str, Any]] = {}  # batch: its packages, and why it was withdrawn if it was
        self.support: dict[tuple[str, str, str], set[str]] = {}  # row: the batches with exactly this content
        self.refused: dict[str, str] = {}  # withdrawn packages

    def absorb(
        self, batch: Batch, claimed_aliases: dict[str, str] | None = None, package: str | None = None
    ) -> dict[str, int]:
        """Add a batch. `claimed_aliases` maps a key here to `namespace/key` elsewhere.

        `package` is the digest of the exact bytes the batch was read from. The same batch in another package that
        still stands is a second source for it. Withdrawn sources are refused.
        """
        if (not batch.namespace.strip() or any(screen(table) != "research" for table in batch.tables)
                or any(not row.key.strip() or not DIGEST.fullmatch(row.digest)
                       for rows in batch.tables.values() for row in rows)
                or batch.digest != batch_digest(batch.namespace, batch.tables)):
            raise ContractError("batch_mismatch")
        if package is not None and not DIGEST.fullmatch(package):
            raise ContractError("invalid_digest")
        source = self.sources.get(batch.digest, {"packages": [], "withdrawn": None})
        packages = sorted({*source["packages"], *([package] if package else [])})
        if package in self.refused or not self._stands({**source, "packages": packages}):
            raise ContractError("source_withdrawn")
        counts = {"new": 0, "duplicate": 0, "conflicting": 0}
        pending: dict[tuple[str, str, str], str] = {}
        agreed: list[tuple[str, str, str]] = []
        for table, rows in sorted(batch.tables.items()):
            for row in rows:
                at = (batch.namespace, table, row.key)
                known = self.rows.get(at, pending.get(at))
                if known is None:
                    pending[at] = row.digest
                    agreed.append(at)
                    counts["new"] += 1
                elif known == row.digest:
                    agreed.append(at)
                    counts["duplicate"] += 1
                else:
                    counts["conflicting"] += 1
                    self._conflict("content_changed", at, batch=batch.digest, digest=row.digest)
        for key, other in sorted((claimed_aliases or {}).items()):
            foreign, _, _ = other.partition("/")
            if foreign != batch.namespace:
                counts["conflicting"] += 1
                self._conflict("cross_project_alias", (batch.namespace, "alias", key))
        self.rows.update(pending)
        self.batches.add(batch.digest)
        for at in agreed:
            self.support.setdefault(at, set()).add(batch.digest)
        self.sources[batch.digest] = {**source, "packages": packages}
        return counts

    def _stands(self, source: dict[str, Any]) -> bool:
        """Not withdrawn itself, and not every package it came in is withdrawn."""
        packages = source["packages"]
        return source["withdrawn"] is None and (not packages or any(item not in self.refused for item in packages))

    def live(self) -> set[str]:
        """The batches that still stand."""
        return {digest for digest, source in self.sources.items() if self._stands(source)}

    def save(self) -> dict[str, Any]:
        """The whole history as a ``recovery.history`` payload. Private: it holds row keys."""
        return {
            "schema_version": "1.1.0",
            "rows": [
                {"namespace": at[0], "table": at[1], "key": at[2], "digest": digest, "batches": sorted(self.support.get(at, ()))}
                for at, digest in sorted(self.rows.items())
            ],
            "batches": sorted(self.batches),
            "conflicts": sorted(self.conflicts, key=lambda row: sorted(row.items())),
            "sources": [{"batch": digest, **source} for digest, source in sorted(self.sources.items())],
            "refused": [{"package": digest, "reason": reason} for digest, reason in sorted(self.refused.items())],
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
            if row.get("batches"):
                history.support[at] = set(row["batches"])
        history.batches = set(payload["batches"])
        history.conflicts = [dict(row) for row in payload["conflicts"]]
        for source in payload.get("sources", ()):
            if source["batch"] in history.sources:
                raise ContractError("source_repeated")
            history.sources[source["batch"]] = {"packages": sorted(source["packages"]), "withdrawn": source["withdrawn"]}
        history.refused = {row["package"]: row["reason"] for row in payload.get("refused", ())}
        if len(history.refused) != len(payload.get("refused", ())):
            raise ContractError("source_repeated")
        named = set().union(*history.support.values(), (row["batch"] for row in history.conflicts if "batch" in row))
        if not named <= history.sources.keys() <= history.batches:
            raise ContractError("unknown_source")  # a row rests on a batch that the record does not explain
        return history

    def _conflict(self, code: str, at: tuple[str, str, str], **rival: str) -> None:
        row = {"code": code, "namespace": at[0], "table": at[1], "key": at[2], **rival}
        if row not in self.conflicts:
            self.conflicts.append(row)
