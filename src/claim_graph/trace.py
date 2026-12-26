"""From each claim to the code and tests behind it, and what is missing on the way."""

from typing import Any

from .assess import _View
from .graph import Graph


def traceability(graph: Graph, now: str) -> list[dict[str, Any]]:
    """One row per proposition. A complete row is a map, not support: see ``assess`` for that."""
    view, rows = _View(graph, now, lambda item: False), []
    for key, claim in graph.nodes.items():
        if claim["kind"] != "proposition":
            continue
        evidence = [
            (graph.nodes[item["from"]], item) for item in graph.into("supports", key)
        ]
        runs = [pair for pair in evidence if pair[0]["kind"] in ("observation", "reproduction")]
        places: dict[str, dict[str, str]] = {}
        for source, _ in evidence:
            for name in sorted(view.reach(source["id"])):
                for item in graph.out("depends_on", name):
                    target = graph.nodes[item["to"]]
                    if target["kind"] in ("implementation", "specification", "fixture"):
                        state = view.fault(target) or ("current" if view.pinned(item) else "changed")
                        if places.get(target["id"], {}).get("state", "current") == "current":
                            places[target["id"]] = {
                                "node": target["id"], "kind": target["kind"], "state": state}
        kinds = {place["kind"] for place in places.values()}
        gaps = set()
        if not runs:
            gaps.add("no_run")
        elif not any(source["outcome"] == "PASS" for source, _ in runs):
            gaps.add("no_passing_run")
        if "implementation" not in kinds:
            gaps.add("no_implementation")
        if "specification" not in kinds and not any(s["kind"] == "specification" for s, _ in evidence):
            gaps.add("no_specification")
        if any(place["state"] != "current" for place in places.values()):
            gaps.add("place_changed")
        if graph.into("contradicts", key):
            gaps.add("contradiction_recorded")
        rows.append({
            "claim": key,
            "property": claim["scope"]["property"],
            "evidence": sorted(
                [{"node": s["id"], "method": s["method"], "why_not": view.failure(e) or "counts"}
                 for s, e in evidence], key=lambda row: row["node"]),
            "against": sorted(item["from"] for item in graph.into("contradicts", key)),
            "places": [places[name] for name in sorted(places)],
            "gaps": sorted(gaps),
        })
    return rows
