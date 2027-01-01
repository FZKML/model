"""Everything above an item, read from the ledger so that an edited database cannot shorten it."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, sha256

CANDIDATE, DECISION = "admission.candidate", "admission.decision"
DERIVATION = "admission.derivation"

MAX_DEPTH = 32
"""Longest chain of items, the first included."""
MAX_RECORDS = 1024
"""Distinct items in one lineage. A shared ancestor counts once."""

_COPIED = ("content_digest", "author", "sources", "parents", "claim")


@dataclass(frozen=True)
class Entry:
    key: str
    record: Record
    candidate: Record | None
    """What the author handed in. None for a mechanical copy."""

    @property
    def parents(self) -> list[str]:
        return list(self.record["payload"]["parents"])

    @property
    def admitted(self) -> bool:
        return bool(self.record["envelope"]["kind"] in (DECISION, DERIVATION))


@dataclass(frozen=True)
class Lineage:
    entries: dict[str, Entry]
    """Ancestors first."""
    authors: dict[str, frozenset[str]]
    """For each key: whoever wrote it or anything above it."""
    domains: dict[str, frozenset[str]]
    """For each key: the review domains of its candidate and its source lessons."""

    def __iter__(self) -> Iterator[Entry]:
        return iter(self.entries.values())

    @property
    def sources(self) -> set[str]:
        return {source["identity"] for entry in self for source in entry.record["payload"]["sources"]}


def head(ledger: Ledger, key: str) -> Record:
    for kind in (DECISION, DERIVATION, CANDIDATE):
        record = ledger.head(kind, key)
        if record is not None:
            return record
    raise ContractError("unknown_item")


def trace(
    ledger: Ledger, roots: Iterable[str], *, depth: int | None = None, records: int | None = None,
    known: dict[str, Entry] | None = None,
) -> Lineage:
    """Visit every item above ``roots`` once. Refuse a cycle, a gap, or more than the limits allow.

    Without limits the walk still ends, because no item is visited twice. ``known`` keeps checked
    entries between walks, for a caller that looks at many items at one moment.
    """
    known = {} if known is None else known
    entries: dict[str, Entry] = {}
    height: dict[str, int] = {}
    open_: dict[str, Entry] = {}
    todo = [(key, False) for key in sorted(set(roots), reverse=True)]
    asked = {key for key, _ in todo}
    while todo:
        key, done = todo.pop()
        if done:
            entry = open_.pop(key)
            height[key] = 1 + max((height[parent] for parent in entry.parents), default=0)
            if depth is not None and height[key] > depth:
                raise ContractError("lineage_too_deep")
            entries[key] = entry
            continue
        if key in entries:
            continue
        if key in open_:
            raise ContractError("lineage_cycle")
        if records is not None and len(entries) + len(open_) >= records:
            raise ContractError("lineage_too_large")
        entry = open_[key] = known.get(key) or _entry(ledger, key)
        if key not in asked and not entry.admitted:
            raise ContractError("parent_not_admitted")
        todo.append((key, True))
        todo += [(parent, False) for parent in entry.parents if parent not in entries]
    authors: dict[str, frozenset[str]] = {}
    domains: dict[str, frozenset[str]] = {}
    for key, entry in entries.items():
        if key not in known:
            _consistent(entry)
            known[key] = entry
        own = {entry.record["payload"]["author"]} if entry.candidate else set()
        authors[key] = frozenset(own.union(*(authors[parent] for parent in entry.parents)))
        domain = {entry.candidate["payload"]["domain"]} if entry.candidate else set()
        domains[key] = frozenset(domain.union(*(domains[parent] for parent in entry.parents)))
    return Lineage(entries, authors, domains)


def _entry(ledger: Ledger, key: str) -> Entry:
    record = head(ledger, key)
    kind = record["envelope"]["kind"]
    if kind == DERIVATION:
        return Entry(key, record, None)
    candidate = record if kind == CANDIDATE else ledger.get(record["payload"]["candidate"])
    if candidate is None:
        raise ContractError("unknown_item")
    return Entry(key, record, candidate)


def _consistent(entry: Entry) -> None:
    """A key is the digest of what was handed in, and a decision repeats it. Otherwise it was forged."""
    payload: dict[str, Any] = entry.record["payload"]
    if entry.candidate is None:
        sound = entry.key == f"memory:derived:{sha256(canonical(payload))[7:]}"
    else:
        body, envelope = entry.candidate["payload"], entry.candidate["envelope"]
        sound = (
            envelope["kind"] == CANDIDATE
            and entry.key == envelope["subject"]["id"] == f"memory:item:{sha256(canonical(body))[7:]}"
            and all(payload[name] == body[name] for name in _COPIED)
        )
    if not sound:
        raise ContractError("lineage_mismatch")
