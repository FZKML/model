"""Is each recorded citation usable as it stands? Works on the catalogue alone, fetches nothing."""

from typing import Any

from .catalogue import Catalogue


def _before(a: str, b: str) -> bool:
    """Certainly earlier. ``2029`` and ``2029-03`` are not ordered, because the month is unknown."""
    size = min(len(a), len(b))
    return a[:size] < b[:size]


def _carried(cited: dict[str, Any], key: str, citing: dict[str, Any]) -> bool:
    """The citing version states the same assumption, in the same words or as the same condition."""
    wanted = next(entry for entry in cited["assumptions"] if entry["id"] == key)
    return any(
        entry["text"] == wanted["text"]
        or ("condition" in wanted and entry.get("condition") == wanted["condition"])
        for entry in citing["assumptions"]
    )


def check_citations(catalogue: Catalogue) -> list[dict[str, Any]]:
    """Problems per citation. An empty list means that none of these checks failed, no more."""
    rows = []
    for key, citing in sorted(catalogue.versions.items()):
        for cited in citing["cites"]:
            target = catalogue.versions[cited["version"]]
            result = catalogue.result(target["id"], cited["result"])
            assert result is not None
            problems = set()
            if _before(citing["date"], target["date"]):
                problems.add("cites_a_later_version")
            for notice in catalogue.notices.values():
                if notice["version"] != target["id"] or _before(citing["date"], notice["date"]):
                    continue
                if (notice["results"] and cited["result"] not in notice["results"]):
                    continue
                if cited["use"] == "relies_on":
                    problems.add(f"relied_on_after_{notice['type']}")
            if any(
                catalogue.versions[other]["sequence"] > target["sequence"]
                and _before(catalogue.versions[other]["date"], citing["date"])
                for other in catalogue.related(target["id"])
            ):
                problems.add("newer_version_existed")
            if not any(result["at"].values()):
                problems.add("location_not_given")
            if cited["use"] == "relies_on":
                if target["source_class"] == "generated_explanation":
                    problems.add("relies_on_generated_explanation")
                if target["id"] == key:
                    problems.add("relies_on_itself")
                elif any(not _carried(target, name, citing) for name in result["assumptions"]):
                    # Relying on a result imports its assumptions. Dropping one widens the claim.
                    problems.add("assumption_not_carried")
            if problems:
                rows.append({
                    "citing": key, "version": target["id"], "result": cited["result"],
                    "use": cited["use"], "problems": sorted(problems),
                })
    return rows
