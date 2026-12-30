"""Check that a catalogue agrees with itself before anything relies on it."""

from collections import Counter, defaultdict
from typing import Any

from .catalogue import occurrence_id, stable_id


def check_lineage(catalogue: dict[str, Any]) -> list[dict[str, str]]:
    """Every contradiction as a code and the id it concerns. An empty list proves nothing more."""
    found: set[tuple[str, str]] = set()
    assets = {asset["id"]: asset for asset in catalogue["assets"]}
    rows = catalogue["occurrences"]
    for kind in ("assets", "occurrences"):
        counted = Counter(item["id"] for item in catalogue[kind])
        found |= {("id_repeated", key) for key, count in counted.items() if count > 1}

    used = {row["asset"] for row in rows}
    for key, asset in assets.items():
        digest = asset["digest"]
        if key not in used:
            found.add(("asset_without_occurrence", key))
        if asset["kind"] == "bytes" and (digest is None or key != f"bytes:{digest[7:]}"):
            found.add(("asset_id_mismatch", key))
        if asset["kind"] == "native" and (digest is not None or not key.startswith("native:")):
            found.add(("asset_id_mismatch", key))
        for member in asset["members"] or ():
            wanted = f"bytes:{member['digest'][7:]}" if member["digest"] else None
            if member["asset"] != wanted or (member["status"] == "read") != (wanted is not None):
                found.add(("member_mismatch", key))

    places = Counter(tuple(row[k] for k in ("scope", "provider", "parent", "place")) for row in rows)
    content: dict[tuple[str, ...], set[str]] = defaultdict(set)
    native: dict[tuple[str, str], set[str]] = defaultdict(set)
    gaps = {(gap["code"], gap["where"]) for gap in catalogue["gaps"]}
    for row in rows:
        revision = (row["provider"], row["object"], row["revision"])
        if row["id"] != occurrence_id(row):
            found.add(("occurrence_id_mismatch", row["id"]))
        if places[row["scope"], row["provider"], row["parent"], row["place"]] > 1:
            found.add(("place_repeated", row["id"]))
        if row["scope"] not in catalogue["scopes"]:
            found.add(("scope_unknown", row["id"]))
        if (row["asset"] is not None) != (row["access"] == "readable"):
            found.add(("access_mismatch", row["id"]))
        if row["asset"] is None:
            continue
        if row["asset"] not in assets:
            found.add(("asset_unknown", row["id"]))
        elif assets[row["asset"]]["kind"] == "native":
            native[row["provider"], row["object"]].add(row["revision"])
            if row["asset"] != stable_id("native", *revision):
                found.add(("asset_id_mismatch", row["asset"]))
        content[revision].add(row["asset"])
    for row in rows:
        if len(content[row["provider"], row["object"], row["revision"]]) > 1:
            found.add(("revision_conflict", row["id"]))  # One revision cannot be two contents.
        source = row["export_of"]
        if source is None:
            continue
        if source["asset"] != stable_id("native", row["provider"], source["object"], source["revision"]) or (
            source["asset"] == row["asset"]
        ):
            found.add(("export_mismatch", row["id"]))
        seen = native[row["provider"], source["object"]]
        if len(seen) > 1 and ("ambiguous_export_source", row["place"]) not in gaps:
            found.add(("export_gap_missing", row["id"]))
        code = "export_source_not_seen" if not seen else "stale_export"
        if source["revision"] not in seen and (code, row["place"]) not in gaps:
            found.add(("export_gap_missing", row["id"]))
    return [{"code": code, "where": where} for code, where in sorted(found)]
