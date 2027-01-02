"""What a catalogue holds for each field, with proved, measured, repeated and asserted kept apart."""

import re
from collections import Counter
from collections.abc import Sequence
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


def _catalogue(record: Record) -> Catalogue:
    checked = verify(record)
    if checked["envelope"]["kind"] != "literature.catalogue":
        raise ContractError("wrong_kind")
    return Catalogue(checked["payload"])


def find_results(record: Record, field: str, *, versions: frozenset[str]) -> list[dict[str, Any]]:
    """Return exact edition pins from a caller-authorized catalogue, without excerpt text."""
    catalogue = _catalogue(record)
    found = []
    for edition in sorted(versions & catalogue.versions.keys()):
        version = catalogue.versions[edition]
        for result in sorted(version["results"], key=lambda item: item["id"]):
            if result.get("field") != field:
                continue
            location = dict(result["at"])
            problems = set(standing(catalogue, edition, result["id"]))
            if not any(value is not None for value in location.values()):
                problems.add("location_not_given")
            artifact = version["artifact_digest"]
            if artifact is None:
                problems.add("edition_not_pinned")
            found.append({
                "catalogue": record["envelope"]["digest"],
                "version": edition,
                "result": result["id"],
                "source_class": version["source_class"],
                "reported_nature": result["nature"],
                "artifact": artifact,
                "at": location,
                "standing": sorted(problems),
                "repeated": replication(catalogue, edition, result["id"]),
            })
    return found


def coverage(record: Record, fields: Sequence[str], *, versions: frozenset[str]) -> dict[str, Any]:
    """Aggregate a caller-authorized catalogue for explicitly permitted editions.

    Counts describe only that view. No document identifiers, anchors, or excerpts are returned.
    """
    catalogue = _catalogue(record)
    if (not 0 < len(fields) <= 64
            or any(not isinstance(field, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", field) for field in fields)
            or len(set(fields)) != len(fields)):
        raise ContractError("invalid_coverage_fields")
    cells: dict[str, Counter[str]] = {field: Counter() for field in sorted(fields)}
    by_class: dict[str, Counter[str]] = {field: Counter() for field in cells}
    unclassified = 0
    for edition in sorted(versions & catalogue.versions.keys()):
        version = catalogue.versions[edition]
        for result in version["results"]:
            field = result.get("field")
            if field is None:
                unclassified += 1
            if field not in cells:
                continue
            counts = cells[field]
            counts["results"] += 1
            by_class[field][version["source_class"]] += 1
            if not version["artifact_digest"]:
                counts["unversioned"] += 1
            if not version["identity"]:
                counts["identity_missing"] += 1
            if not any(value is not None for value in result["at"].values()):
                counts["location_missing"] += 1
            if standing(catalogue, edition, result["id"]):
                counts["cautions"] += 1
            repeated = replication(catalogue, edition, result["id"])
            for kind in ("replication", "reproduction"):
                if repeated[kind] == "confirmed":
                    counts[f"{kind}_reported"] += 1
    keys = ("results", "unversioned", "identity_missing", "location_missing", "cautions",
            "replication_reported", "reproduction_reported")
    return {
        "fields": [{
            "field": name,
            "status": "recorded" if counts["results"] else "not_observed",
            **{key: counts[key] for key in keys},
            "source_classes": dict(sorted(by_class[name].items())),
        } for name, counts in cells.items()],
        "unclassified_results": unclassified,
        "independent_acceptance": "NOT_OBTAINED",
    }
