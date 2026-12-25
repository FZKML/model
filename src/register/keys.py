"""Show how resource and evidence keys in a batch and in the register fit together."""

from typing import Any

from .snapshot import Register, Values


def reconcile_keys(
    profile: dict[str, Any], tables: dict[str, list[Values]], register: Register
) -> dict[str, Any]:
    """Private: lists keys. Each legacy key is shown under its canonical one, and never replaced."""
    layout = {table["role"]: table for table in profile["tables"] if table["role"] != "other"}
    aliases = {(a["table"], a["legacy"]): a["canonical"] for a in profile["aliases"]}

    def canonical(role: str, key: str) -> str:
        return aliases.get((layout[role]["name"], key), key)

    def rows(role: str) -> list[Values]:
        table = layout[role]
        return [row for row in tables.get(table["name"], []) if set(row) == set(table["columns"])]

    found: dict[str, Any] = {}
    names: dict[str, set[str]] = {}
    for role, table in layout.items():
        staged = {canonical(role, row[table["key"]]) for row in rows(role)}
        stored = set(register.rows.get(table["tab"], {}))
        found[role] = {
            "only_staged": sorted(staged - stored), "only_register": sorted(stored - staged),
            "in_both": sorted(staged & stored),
        }
        names[role] = staged | stored
    evidence = layout["evidence"]
    pairs = {
        (canonical("evidence", row[evidence["key"]]), canonical("resource", row[evidence["source_key"]]))
        for row in [*register.rows.get(evidence["tab"], {}).values(), *rows("evidence")]
        if evidence["key"] in row and evidence["source_key"] in row
    }
    sources: dict[str, set[str]] = {}
    for key, source in pairs:
        sources.setdefault(key, set()).add(source)
    legacy = {a["legacy"] for a in profile["aliases"] if a["table"] == layout["resource"]["name"]}
    legacy_evidence = {a["legacy"] for a in profile["aliases"] if a["table"] == evidence["name"]}
    return {
        **found,
        "evidence_without_resource": sorted(key for key, source in pairs if source not in names["resource"]),
        "evidence_with_several_resources": sorted(key for key, found in sources.items() if len(found) > 1),
        "resources_without_evidence": sorted(names["resource"] - {source for _, source in pairs}),
        # Keys are separate for each role. The same text in both is suspicious, and stays two keys.
        "same_text_in_both_roles": sorted(names["resource"] & names["evidence"]),
        "legacy_still_in_register": sorted(
            (legacy & set(register.rows.get(layout["resource"]["tab"], {})))
            | (legacy_evidence & set(register.rows.get(evidence["tab"], {})))
        ),
    }
