"""Build a register snapshot from pages, and compare it with the confirmed layout."""

import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError

Values = dict[str, str]


@dataclass
class Register:
    """A snapshot of one candidate register. `rows` maps tab -> key -> values."""

    id: str
    version: int
    rows: dict[str, dict[str, Values]]
    owners: dict[tuple[str, str], str] = field(default_factory=dict)  # (tab, key) -> namespace
    columns: dict[str, list[str]] = field(default_factory=dict)  # tab -> header row
    complete: bool = False
    """Only ``read_register`` can say that every page arrived."""


@dataclass(frozen=True)
class SheetPage:
    """Some rows of one tab. ``total`` and ``version`` are what the provider reported with them."""

    tab: str
    start: int  # of the first row here, counted from 0 without the header
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    total: int
    version: int


def read_register(
    register_id: str, profile: dict[str, Any], pages: Iterable[SheetPage],
    owners: dict[tuple[str, str], str] | None = None,
) -> Register:
    """Refuse a snapshot with a hole, from two versions, or with a key that names two rows.

    Receiving a page twice is harmless.
    """
    tabs: dict[str, set[SheetPage]] = defaultdict(set)
    for page in pages:
        tabs[page.tab].add(page)
    versions = {page.version for found in tabs.values() for page in found}
    if not versions:
        raise ContractError("incomplete_snapshot")
    if len(versions) != 1:
        raise ContractError("snapshot_changed")
    keys = {table["tab"]: table["key"] for table in profile["tables"]}
    register = Register(register_id, versions.pop(), {}, dict(owners or {}), complete=True)
    for tab, found in sorted(tabs.items()):
        if len({(page.header, page.total) for page in found}) != 1:
            raise ContractError("snapshot_changed")
        cells = [cell for page in found for line in (page.header, *page.rows) for cell in line]
        if not all(isinstance(cell, str) for cell in cells):
            raise ContractError("wrong_type_in_register")
        rows: list[tuple[str, ...]] = []
        ordered = sorted(found, key=lambda page: (page.start, len(page.rows)))
        for page in ordered:
            if page.start != len(rows):
                raise ContractError("incomplete_snapshot")
            rows += page.rows
        header = ordered[0].header
        if len(rows) != ordered[0].total:
            raise ContractError("incomplete_snapshot")
        if len(set(header)) != len(header) or any(len(row) != len(header) for row in rows):
            raise ContractError("ambiguous_columns")
        register.columns[tab] = list(header)
        register.rows[tab] = {}
        # Without its key column a tab cannot be matched. compare_layout reports it.
        if keys.get(tab) in header:
            register.rows[tab] = _keyed(header, keys[tab], rows)
    return register


def _keyed(header: tuple[str, ...], column: str, rows: list[tuple[str, ...]]) -> dict[str, Values]:
    found: dict[str, Values] = {}
    for row in rows:
        if not any(row):
            continue  # An empty line in a sheet.
        values = dict(zip(header, row, strict=True))
        key = values[column]
        if not key or key != key.strip():
            raise ContractError("bad_key_in_register")
        if key in found:
            raise ContractError("key_repeated_in_register")
        found[key] = values
    return found


def compare_layout(profile: dict[str, Any], register: Register) -> dict[str, Any]:
    """Name each difference between the confirmed tabs and columns and the ones that exist."""
    wanted, present = set(profile["tabs"]), set(register.rows)
    missing, unexpected = sorted(wanted - present), sorted(present - wanted)
    tables = []
    for table in profile["tables"]:
        if table["tab"] not in present:
            continue
        columns, header = table["columns"], register.columns.get(table["tab"])
        tables.append({
            "table": table["name"], "tab": table["tab"], "known": header is not None,
            "missing": [name for name in columns if name not in (header or ())],
            "unexpected": [name for name in header or () if name not in columns],
            "reordered": header is not None and header != columns and sorted(header) == sorted(columns),
            "same": header == columns,
        })
    return {
        "missing_tabs": missing, "unexpected_tabs": unexpected,
        # Probably renamed. A person decides. No name is corrected here.
        "similar_tabs": [[a, b] for a in missing for b in unexpected if _plain(a) == _plain(b)],
        "tables": tables,
        "same": not missing and not unexpected and all(table["same"] for table in tables),
    }


def _plain(name: str) -> str:
    return "".join(filter(str.isalnum, unicodedata.normalize("NFKC", name).casefold()))
