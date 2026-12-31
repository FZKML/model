"""Decide what a withdrawn source would take out of the register. Writes nothing."""

from collections import Counter
from collections.abc import Iterable
from typing import Any

from recovery import History, standing
from recovery.batches import row_digest

from .confirmation import Confirmed
from .plan import find_register
from .snapshot import Register

RETRACTIONS = ("retract", "gone", "conflicting", "pending", "rejected")


def retraction(
    profile: dict[str, Any],
    withdrawn: Iterable[tuple[str, str]] | History,
    candidates: list[Register],
    imported: dict[tuple[str, str], str],
    owner: Confirmed | None = None,
) -> dict[str, Any]:
    """Classify withdrawn rows from a history or an explicit sequence of (table, key) pairs.

    History contributes only unsupported rows in the register's own namespace.
    ``imported`` is the same as for ``plan``.

    Only a row that we wrote and nobody edited since can go. Evidence that would lose its resource is listed as
    well, although its own source still stands: a person decides about it.
    """
    register, blockers = find_register(profile, candidates, owner)
    if isinstance(withdrawn, History):
        withdrawn = ((table, key) for (namespace, table, key), state in standing(withdrawn).items()
                     if namespace == profile["namespace"] and state == "unsupported")
    layout = {table["name"]: table for table in profile["tables"]}
    aliases = {(a["table"], a["legacy"]): a["canonical"] for a in profile["aliases"]}
    wanted = {(table, aliases.get((table, key), key)) for table, key in withdrawn}
    rows = [_row(table, key, layout.get(table), register, imported, profile, aliases) for table, key in sorted(wanted)]

    resource = next(table for table in layout.values() if table["role"] == "resource")
    evidence = next(table for table in layout.values() if table["role"] == "evidence")
    lost = {row["key"] for row in rows if (row["table"], row["outcome"]) == (resource["name"], "retract")}
    for key, values in sorted(register.rows.get(evidence["tab"], {}).items()):
        source = values.get(evidence["source_key"])
        name = aliases.get((evidence["name"], key), key)
        if (evidence["name"], name) not in wanted and aliases.get((resource["name"], source), source) in lost:
            rows.append({"table": evidence["name"], "key": key, "previous": row_digest(values),
                         "outcome": "pending", "reason": "resource_withdrawn"})
    if any(row["outcome"] == "conflicting" for row in rows):
        blockers.add("conflicts_present")
    if any(row["reason"] == "resource_withdrawn" for row in rows):
        blockers.add("evidence_without_resource")
    if any(row["outcome"] == "rejected" for row in rows):
        blockers.add("unknown_table")
    return {
        "schema_version": "1.0.0",
        "register": {"id": register.id, "version": register.version},
        "status": "blocked" if blockers else "ready",
        "blockers": sorted(blockers),
        "rows": sorted(rows, key=lambda row: (row["table"], row["key"])),
    }


def _row(
    name: str, key: str, table: dict[str, Any] | None, register: Register, imported: dict[tuple[str, str], str],
    profile: dict[str, Any], aliases: dict[tuple[str, str], str],
) -> dict[str, Any]:
    row: dict[str, Any] = {"table": name, "key": key, "previous": None}
    if table is None:
        return row | {"outcome": "rejected", "reason": "unknown_table"}
    tab, last = register.rows.get(table["tab"]), imported.get((name, key))
    if tab is None:
        return row | {"outcome": "pending", "reason": "missing_tab"}
    if {old for (where, old), new in aliases.items() if (where, new) == (name, key)} & set(tab):
        return row | {"outcome": "conflicting", "reason": "legacy_key_in_register"}
    if key not in tab:
        return row | {"outcome": "gone", "reason": "never_imported" if last is None else "already_removed"}
    row["previous"] = row_digest(tab[key])
    if register.owners.get((table["tab"], key), profile["namespace"]) != profile["namespace"]:
        return row | {"outcome": "conflicting", "reason": "key_owned_by_another_namespace"}
    if last is None:
        return row | {"outcome": "conflicting", "reason": "not_written_by_an_import"}
    if last != row["previous"]:
        return row | {"outcome": "conflicting", "reason": "register_was_edited"}
    return row | {"outcome": "retract", "reason": "source_withdrawn"}


def retraction_report(result: dict[str, Any]) -> dict[str, Any]:
    """Public counts. Keys, digests and the register identity are left out."""
    outcomes = Counter(row["outcome"] for row in result["rows"])
    reasons = Counter(row["reason"] for row in result["rows"])
    return {
        "schema_version": "1.0.0",
        "status": result["status"],
        "blockers": result["blockers"],
        "rows": len(result["rows"]),
        "outcomes": {name: outcomes[name] for name in RETRACTIONS},
        "reasons": [{"code": code, "count": count} for code, count in sorted(reasons.items())],
    }
