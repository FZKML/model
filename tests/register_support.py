"""A synthetic register layout and staging batch. No name here comes from a real register."""

from typing import Any

from support import digest

from register import Confirmed, Register, SheetPage, layout_digest
from register import plan as register_plan

NAMESPACE = "SYNTHETIC-LOCAL"
SIZES = (40, 40, 40, 40, 40, 40, 6, 6, 6)  # nine tables, 258 rows


def columns(role: str, count: int) -> list[str]:
    return [f"{role}_field_{n:02d}" for n in range(1, count + 1)]


def profile(**changes: Any) -> dict[str, Any]:
    tables = []
    for n in range(9):
        role = ("resource", "evidence")[n] if n < 2 else "other"
        names = columns(role, {"resource": 19, "evidence": 10}.get(role, 4))
        tables.append(
            {
                "name": f"table_{n + 1}",
                "role": role,
                "tab": f"Synthetic tab {n + 1:02d}",
                "key": names[0],
                "source_key": names[1] if role == "evidence" else None,
                "columns": names,
            }
        )
    return {
        "schema_version": "1.0.0",
        "synthetic": True,
        "namespace": NAMESPACE,
        "register_id": "synthetic:register",
        "owner_confirmation": {"confirmed": True, "statement": digest("0")},
        "tabs": [f"Synthetic tab {n:02d}" for n in range(1, 29)],
        "tables": tables,
        "aliases": [],
        **changes,
    }


def confirmed(layout: dict[str, Any], version: int = 1) -> Confirmed:
    """The result of a successful check. test_register.Owner covers the check itself."""
    return Confirmed(layout["register_id"], version, layout_digest(layout), digest("0"))


def plan(layout: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
    """``register.plan`` with the owner's confirmation, unless the test passes its own."""
    return register_plan(layout, *args, **{"owner": confirmed(layout), **kwargs})


def pages(size: int = 7, **contents: list[tuple[str, ...]]) -> list[SheetPage]:
    """The synthetic register as a provider would return it. ``contents`` maps a table to its rows."""
    layout = {table["tab"]: table for table in profile()["tables"]}
    found = []
    for tab in profile()["tabs"]:
        header = tuple(layout[tab]["columns"]) if tab in layout else ("note",)
        rows = contents.get(layout[tab]["name"], []) if tab in layout else []
        for start in range(0, max(len(rows), 1), size):
            found.append(SheetPage(tab, start, header, tuple(rows[start : start + size]), len(rows), 5))
    return found


def staging() -> dict[str, list[dict[str, str]]]:
    out = {}
    for table, size in zip(profile()["tables"], SIZES, strict=True):
        out[table["name"]] = [
            {column: f"{table['name']}-{row}-{i}" for i, column in enumerate(table["columns"])}
            for row in range(size)
        ]
    for row, values in enumerate(out["table_2"]):
        values["evidence_field_02"] = f"table_1-{row}-0"
    return out


def register(**changes: Any) -> Register:
    options = {
        "id": "synthetic:register",
        "version": 5,
        "rows": {tab: {} for tab in profile()["tabs"]},
        "columns": {table["tab"]: table["columns"] for table in profile()["tables"]},
        "complete": True,
    }
    return Register(**{**options, **changes})
