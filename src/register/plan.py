"""Decide, for every staged row, what an authorized import would do with it."""

from collections import Counter, defaultdict
from typing import Any

from fzkml_common import ContractError, validate
from recovery import Row, batch_digest, screen
from recovery.batches import row_digest

from .confirmation import Confirmed, layout_digest
from .snapshot import Register, Values, compare_layout

OUTCOMES = ("new", "updated", "duplicate", "rejected", "conflicting", "pending")

def check_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Validate the owner-supplied layout: 28 tabs, 19 resource and 10 evidence columns."""
    validate(profile, "register/profile-1.0.0.json")
    names = [table["name"] for table in profile["tables"]]
    tabs = [table["tab"] for table in profile["tables"]]
    if len(set(names)) != len(names) or len(set(tabs)) != len(tabs):
        raise ContractError("ambiguous_route")  # each table goes to one tab, once
    if not set(tabs) <= set(profile["tabs"]):
        raise ContractError("unknown_tab")
    sizes = {table["role"]: len(table["columns"]) for table in profile["tables"]}
    if sizes.get("resource") != 19 or sizes.get("evidence") != 10:
        raise ContractError("wrong_column_count")
    for role in ("resource", "evidence"):
        if sum(table["role"] == role for table in profile["tables"]) != 1:
            raise ContractError("ambiguous_route", role)
    for table in profile["tables"]:
        if table["key"] not in table["columns"]:
            raise ContractError("unknown_key_column")
        if (table["role"] == "evidence") != (table["source_key"] is not None) or (
            table["source_key"] is not None and table["source_key"] not in table["columns"]
        ):
            raise ContractError("unknown_key_column", "source_key")
    if {alias["table"] for alias in profile["aliases"]} - set(names):
        raise ContractError("unknown_table")
    legacy = [alias["legacy"] for alias in profile["aliases"]]
    if len(set(legacy)) != len(legacy) or set(legacy) & {
        alias["canonical"] for alias in profile["aliases"]
    }:
        raise ContractError("ambiguous_alias")
    return profile


def find_register(
    profile: dict[str, Any], candidates: list[Register], owner: Confirmed | None
) -> tuple[Register, set[str]]:
    """The register to compare with, and everything that forbids relying on it."""
    check_profile(profile)
    blockers: set[str] = set()
    if owner is None or (owner.register_id, owner.layout) != (profile["register_id"], layout_digest(profile)) or (
        profile["owner_confirmation"] != {"confirmed": True, "statement": owner.statement}
    ):
        blockers.add("register_not_confirmed")
    named = [c for c in candidates if c.id == profile["register_id"]]
    if len(candidates) > 1:
        blockers.add("several_candidate_registers")
    if len(named) != 1:
        blockers.add("register_not_found")
    register = named[0] if len(named) == 1 else Register(profile["register_id"], 0, {})
    if owner is not None and register.version < owner.version:
        blockers.add("register_version_behind")  # an older copy than the one that was confirmed
    if not register.complete:
        blockers.add("incomplete_snapshot")
    layout_now = compare_layout(profile, register)
    if layout_now["missing_tabs"]:
        blockers.add("missing_tab")
    if layout_now["unexpected_tabs"]:
        blockers.add("unexpected_tab")
    if not all(table["same"] for table in layout_now["tables"]):
        blockers.add("column_mismatch")
    return register, blockers


def plan(
    profile: dict[str, Any],
    tables: dict[str, list[Values]],
    candidates: list[Register],
    imported: dict[tuple[str, str], str] | None = None,
    expected: dict[str, int] | None = None,
    owner: Confirmed | None = None,
) -> dict[str, Any]:
    """Classify every row. `imported` maps (table, key) to the digest last written there.

    `owner` comes from `confirm`. The flag in the profile alone confirms nothing.

    A blocked plan still lists every row, so a reviewer sees the whole difference.
    """
    register, blockers = find_register(profile, candidates, owner)
    imported = imported or {}
    layout = {table["name"]: table for table in profile["tables"]}
    aliases = {(a["table"], a["legacy"]): a["canonical"] for a in profile["aliases"]}
    excluded = sorted(name for name in tables if screen(name) != "research")
    staged = {name: rows for name, rows in sorted(tables.items()) if name not in excluded}
    if expected is not None and expected != {name: len(rows) for name, rows in staged.items()}:
        blockers.add("partial_batch")

    rows: list[dict[str, Any]] = []
    digests: dict[str, tuple[Row, ...]] = {}
    for name, values in staged.items():
        found = [_row(name, layout.get(name), aliases, v, i) for i, v in enumerate(values)]
        digests[name] = tuple(Row(r["original_key"] or "", r["digest"]) for r in found)
        if name not in layout:
            blockers.add("unknown_table")
        else:
            _repeats(found)
            for row in found:
                if row["outcome"] is None:
                    _against_register(row, layout[name], register, imported, profile["namespace"], aliases)
        rows += found
    _sources(rows, layout, staged, register, aliases)
    if any(row["outcome"] == "conflicting" for row in rows):
        blockers.add("conflicts_present")
    return {
        "schema_version": "1.0.0",
        "batch": batch_digest(profile["namespace"], digests),
        "register": {"id": register.id, "version": register.version},
        "status": "blocked" if blockers else "ready",
        "blockers": sorted(blockers),
        "excluded_tables": len(excluded),
        "rows": sorted(rows, key=lambda r: (r["table"], r["position"])),
    }


def _row(
    name: str,
    table: dict[str, Any] | None,
    aliases: dict[tuple[str, str], str],
    values: Values,
    position: int,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "table": name,
        "position": position,
        "key": None,
        "original_key": None,
        "digest": row_digest(values),
        "previous": None,
        "outcome": None,
        "reason": None,
    }
    if table is None:
        return row | {"outcome": "rejected", "reason": "unknown_table"}
    if set(values) != set(table["columns"]):
        return row | {"outcome": "rejected", "reason": "wrong_columns"}
    if not all(isinstance(value, str) for value in values.values()):
        return row | {"outcome": "rejected", "reason": "wrong_type"}
    key = values[table["key"]]
    if not key or key != key.strip():
        return row | {"outcome": "rejected", "reason": "bad_key"}
    return row | {"original_key": key, "key": aliases.get((name, key), key)}


def _repeats(rows: list[dict[str, Any]]) -> None:
    groups = defaultdict(list)
    for row in rows:
        if row["outcome"] is None:
            groups[row["key"]].append(row)
    for group in groups.values():
        if len({row["digest"] for row in group}) > 1:
            for row in group:  # no order-based winner
                row |= {"outcome": "conflicting", "reason": "key_repeated_with_other_content"}
        else:
            for row in group[1:]:
                row |= {"outcome": "duplicate", "reason": "repeated_in_batch"}


def _against_register(
    row: dict[str, Any],
    table: dict[str, Any],
    register: Register,
    imported: dict[tuple[str, str], str],
    namespace: str,
    aliases: dict[tuple[str, str], str],
) -> None:
    tab, key = register.rows.get(table["tab"]), row["key"]
    # Every old name of this row, also when the batch already uses the new one.
    legacy = {old for (name, old), new in aliases.items() if (name, new) == (table["name"], key)}
    if tab is None:
        row |= {"outcome": "pending", "reason": "missing_tab"}
        return
    last = imported.get((table["name"], key))
    if legacy & set(tab):
        # The register still has a row under the old key. Writing the new one would make two.
        row |= {"outcome": "conflicting", "reason": "legacy_key_in_register"}
        return
    if key not in tab:
        if last is None:
            row |= {"outcome": "new", "reason": "not_in_register"}
        else:  # a person removed it; do not bring it back
            row |= {"outcome": "conflicting", "reason": "removed_from_register"}
        return
    current = row["previous"] = row_digest(tab[key])
    if register.owners.get((table["tab"], key), namespace) != namespace:
        row |= {"outcome": "conflicting", "reason": "key_owned_by_another_namespace"}
    elif current == row["digest"]:
        row |= {"outcome": "duplicate", "reason": "already_in_register"}
    elif last == current:
        row |= {"outcome": "updated", "reason": "changed_since_last_import"}
    else:
        row |= {"outcome": "conflicting", "reason": "register_was_edited"}


def _sources(
    rows: list[dict[str, Any]],
    layout: dict[str, Any],
    staged: dict[str, list[Values]],
    register: Register,
    aliases: dict[tuple[str, str], str],
) -> None:
    """Join evidence to resources. Evidence without a usable source waits."""
    resource = next(t for t in layout.values() if t["role"] == "resource")
    evidence = next(t for t in layout.values() if t["role"] == "evidence")
    known = set(register.rows.get(resource["tab"], {}))
    for row in rows:
        if row["table"] == resource["name"] and row["outcome"] in ("new", "updated", "duplicate"):
            known |= {row["key"], row["original_key"]}
    for row in rows:
        if row["table"] == evidence["name"] and row["outcome"] in ("new", "updated"):
            source = staged[row["table"]][row["position"]][evidence["source_key"]]
            if source not in known and aliases.get((resource["name"], source)) not in known:
                row |= {"outcome": "pending", "reason": "missing_source"}


def report(result: dict[str, Any]) -> dict[str, Any]:
    """Public counts. Keys, digests and the register identity are left out."""
    counts = Counter(row["outcome"] for row in result["rows"])
    reasons = Counter(row["reason"] for row in result["rows"])
    return {
        "schema_version": "1.0.0",
        "status": result["status"],
        "blockers": result["blockers"],
        "rows": len(result["rows"]),
        "tables": len({row["table"] for row in result["rows"]}),
        "excluded_tables": result["excluded_tables"],
        "outcomes": {name: counts[name] for name in OUTCOMES},
        "reasons": [{"code": k, "count": v} for k, v in sorted(reasons.items())],
    }
