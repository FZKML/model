"""Read Core's published pilot-a1 observer table. Specifications only: no run directory or witness."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fzkml_common import ContractError

TABLE = "specs/privacy/observer-views-pilot-a1-v1.json"
CLASSES = "specs/privacy/accounting-pilot-a1-v1.json"
_ITEMS = {
    "private-input": "private", "private-share": "private", "coordinator-view": "clean",
    "released": "release", "public-identifier": "public", "operational": "operational",
}
_ROLES = ("client", "coordinator", "recipient", "authority", "operator", "auditor", "public")


def load(commit: str, read: Callable[[str], bytes], design: str = "today") -> dict[str, Any]:
    """The case Core's own table makes, with no claim attached.

    Pairs the table leaves out stay out, so an assessment reports them. ``design`` is ``today`` or
    ``target``, the two designs that Core classifies.
    """
    if design not in ("today", "target"):
        raise ContractError("unknown_design")
    table, classes = json.loads(read(TABLE)), json.loads(read(CLASSES))
    observers = sorted({row["observer"] for row in classes["classification"]})
    items = [
        {
            "id": item["id"],
            "class": _ITEMS[item["class"]],
            "reconstructed_from": {"item": "aggregate-share", "threshold": 2}
            if item["id"] == "weighted-sum"
            else None,
        }
        for item in table["items"]
    ]
    # Shares are named only where the table states a number of them.
    held = {"coordinator": ["share-1", "share-2"], "authority": ["share-1", "share-2"],
            "auditor": ["share-1", "share-2"], "recipient-j": ["share-1"]}
    return {
        "schema_version": "1.0.0",
        "source": {"repository": "github.com/fzkml/fzkml", "commit": commit},
        "observers": [
            {"id": key, "role": next(r for r in _ROLES if key.split("-")[0] == r), "members": []}
            for key in observers
        ],
        "items": items,
        "views": [
            {
                "observer": row["observer"],
                "item": row["item"],
                "treatment": row[design].replace("-", "_"),
                "shares": held.get(row["observer"], []) if row["item"] == "aggregate-share" else [],
            }
            for row in classes["classification"]
        ]
        + [
            {"observer": row["observer"], "item": row["item"], "treatment": "not_visible", "shares": []}
            for row in table["views"]
            if row["access"].startswith("none")
        ],
        "claim": {
            "kind": "none", "observers": [], "audience": observers, "basis": [],
            "epsilon": None, "delta": None, "mechanism": None, "accountant": None,
        },
        "rounds": [], "reservations": [], "releases": [], "observations": [],
        "limitations": [str(text)[:4096] for text in table["limitations"]],
    }
