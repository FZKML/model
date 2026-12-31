"""What a catalogue holds for each field, with proved, measured, repeated and asserted kept apart."""

from typing import Any

from fzkml_common import ContractError, Record, verify

from .catalogue import Catalogue, replication, standing

SHOWN = {
    "definition": "defined",
    "theorem": "proved_on_paper",
    "machine_checked_theorem": "proved_by_machine",
    "measurement": "measured",
    "assertion": "asserted",
    "conjecture": "conjectured",
}


def survey(catalogue: Catalogue) -> dict[str, Any]:
    """Every result by field, and where one field leans on another.

    ``shown`` is what the source says it did. ``standing`` lists what speaks against leaning on it now.
    ``implementations`` are places that someone compared with it, not places that satisfy it.
    """
    rows, bridges = [], []
    for key, item in sorted(catalogue.versions.items()):
        for result in item["results"]:
            if "field" not in result:
                raise ContractError("nature_not_recorded")
            generated = item["source_class"] == "generated_explanation"
            rows.append({
                "field": result["field"],
                "version": key,
                "result": result["id"],
                "source_class": item["source_class"],
                "shown": "explained_by_a_generator" if generated else SHOWN[result["nature"]],
                "repeated": replication(catalogue, key, result["id"]),
                "standing": standing(catalogue, key, result["id"]),
                "implementations": sorted(
                    name for name, link in catalogue.links.items()
                    if (link["version"], link["result"]) == (key, result["id"])
                ),
            })
        fields = sorted({result["field"] for result in item["results"]})
        for cited in item["cites"]:
            other = catalogue.result(cited["version"], cited["result"])
            assert other is not None
            if other.get("field") and other["field"] not in fields:
                bridges.append({
                    "from": key, "fields": fields, "to": cited["version"], "result": cited["result"],
                    "field": other["field"], "use": cited["use"],
                    "standing": standing(catalogue, cited["version"], cited["result"]),
                })
    rows.sort(key=lambda row: (row["field"], row["version"], row["result"]))
    return {"results": rows, "bridges": bridges}


def find_results(record: Record, field: str, *, versions: frozenset[str]) -> list[dict[str, Any]]:
    """Return exact edition pins from a caller-authorized catalogue, without excerpt text."""
    checked = verify(record)
    if checked["envelope"]["kind"] != "literature.catalogue":
        raise ContractError("wrong_kind")
    catalogue = Catalogue(checked["payload"])
    found = []
    for row in survey(catalogue)["results"]:
        edition = row["version"]
        if row["field"] != field or edition not in versions:
            continue
        version = catalogue.versions[edition]
        result = catalogue.result(edition, row["result"])
        assert result is not None
        location = dict(result["at"])
        problems = set(row["standing"])
        if not any(value is not None for value in location.values()):
            problems.add("location_not_given")
        artifact = version["artifact_digest"]
        if artifact is None:
            problems.add("edition_not_pinned")
        found.append({
            "catalogue": checked["envelope"]["digest"],
            "version": edition,
            "result": row["result"],
            "source_class": row["source_class"],
            "reported_nature": result["nature"],
            "artifact": artifact,
            "at": location,
            "standing": sorted(problems),
            "repeated": row["repeated"],
        })
    return found
