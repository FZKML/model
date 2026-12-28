"""What a catalogue holds for each field, with proved, measured, repeated and asserted kept apart."""

from typing import Any

from fzkml_common import ContractError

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
