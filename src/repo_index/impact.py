"""Why a change reaches a symbol, shown as one chain of references."""

from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Any

from fzkml_common import ContractError

from .index import _STRUCTURAL, Index, compare
from .link import AMBIGUOUS, NAME_ONLY, RESOLVED

# A chain is as good as its worst step.
_WEAKNESS = {RESOLVED: 0, AMBIGUOUS: 1, NAME_ONLY: 2}
_SEEDS = ("changed", "deleted", "added", "activation_changed", "rebound")
_DOCUMENTS = {"adr", "document", "section", "specification", "json-document", "json-schema",
              "schema-definition"}
_WORKFLOWS = {"workflow", "workflow-job"}


def direct_relationships(index: Index, key: str) -> dict[str, list[dict[str, Any]]]:
    """Cite both endpoints of each direct non-containment edge in one index."""
    if key not in index.symbols:
        raise ContractError("symbol_not_found")
    return {
        direction: [
            {"source": index.citation(edge["source"]), "target": index.citation(edge["target"]),
             "kind": edge["kind"], "confidence": edge["confidence"]}
            for edge in sorted(edges, key=lambda row: (row["source"], row["target"], row["kind"]))
            if edge["kind"] not in _STRUCTURAL
        ]
        for direction, edges in (("incoming", index.incoming(key)), ("outgoing", index.outgoing(key)))
    }


def _group(symbol: dict[str, Any]) -> str:
    if symbol["kind"] in _WORKFLOWS:
        return "workflows"
    if symbol["kind"] in _DOCUMENTS:
        return "documents"
    if symbol["kind"] == "file":
        return "files"
    # A test module is where tests live, not a test that can be run by name.
    if symbol["test"]:
        return "tests" if symbol["kind"] in ("fn", "function", "method") else "test_support"
    return "components"


def chains(
    index: Index, seeds: set[str], also: Index | None = None
) -> dict[str, tuple[str, list[dict[str, str]]]]:
    """For every dependent, the confidence of its best chain and the chain down to a seed.

    Best means: strongest weakest step, then fewest steps, then an assertion before a mere
    reference. ``also`` adds the edges of a second index, for uses that only one side has.
    """
    graphs = [index, *([also] if also else [])]
    best: dict[str, tuple[int, int, int]] = {}
    via: dict[str, dict[str, str]] = {}
    order: dict[str, tuple[tuple[int, int, int], str, str]] = {}
    queue = [((0, 0, 0), key) for key in sorted(seeds)]
    while queue:
        cost, key = heapq.heappop(queue)
        if key in best:
            continue
        best[key] = cost
        for graph in graphs:
            for edge in graph.incoming(key):
                source = edge["source"]
                if edge["kind"] in _STRUCTURAL or source in best or source in seeds:
                    continue
                step = (
                    max(cost[0], _WEAKNESS[edge["confidence"]]),
                    cost[1] + 1,
                    int(edge["kind"] != "asserts"),
                )
                rank = (step, key, edge["kind"])
                if source not in order or rank < order[source]:
                    order[source], via[source] = rank, edge
                    heapq.heappush(queue, (step, source))
    names = {rank: name for name, rank in _WEAKNESS.items()}
    found = {}
    for key in best.keys() - seeds:
        steps, at = [], key
        while at in via:
            steps.append(dict(via[at]))
            at = via[at]["target"]
        found[key] = (names[best[key][0]], steps)
    return found


def explain(old: Index, new: Index) -> dict[str, Any]:
    """What changed between two commits, and for each affected symbol, why it is affected.

    A test listed here refers to something that changed. It was not run, and a missing test does
    not show that nothing depends on the change.
    """
    changes = compare(old, new)
    renamed = {row["from"]: row["to"] for row in changes["rename_candidates"] if row["unique"]}
    kinds = {key: kind for kind in _SEEDS for key in changes[kind]}
    places = {**old.symbols, **new.symbols}
    seeds = [
        {
            "symbol": key,
            "change": kinds[key],
            "interface": key in set(changes["interface_changed"]),
            "renamed_to": renamed.get(key),
            "asserted_in": sorted({*old.asserted_in(key), *new.asserted_in(key)}),
            "reached_by": [],
        }
        for key in sorted(kinds)
    ]
    affected: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rows = {row["symbol"]: row for row in seeds}
    for key, (confidence, steps) in sorted(chains(old, set(kinds), new).items()):
        cause = steps[-1]["target"]
        rows[cause]["reached_by"].append(key)
        affected[_group(places[key])].append(
            {
                "symbol": key,
                "path": places[key]["path"],
                "confidence": confidence,
                "cause": cause,
                "asserts": steps[0]["kind"] == "asserts",
                "chain": steps,
            }
        )
    return {
        "from": changes["from"],
        "to": changes["to"],
        "changes": seeds,
        "affected": {
            name: affected[name]
            for name in ("components", "tests", "test_support", "documents", "workflows", "files")
        },
        "untested": sorted(
            row["symbol"]
            for row in seeds
            if places[row["symbol"]]["public"]
            and places[row["symbol"]]["kind"] not in _DOCUMENTS
            and row["change"] in ("changed", "added")
            and not new.tests_for(row["symbol"])
        ),
        "limitations": [
            "Affected means: refers to it, directly or through others. No test was run.",
            "name-only chains rest on a method name and are often wrong.",
            "untested means that no test names it. Macros and subprocess tests are not seen.",
        ],
    }


def history(indexes: list[Index], name: str) -> list[dict[str, Any]]:
    """One symbol through consecutive commits, oldest first. Follows a rename only if it is unique."""
    if not indexes:
        raise ContractError("no_commits")
    rows: list[dict[str, Any]] = []
    key: str | None = None
    for position, index in enumerate(indexes):
        commit = index.document["repository"]["commit"]
        if key is None:
            found = index.find(name)
            if len(found) > 1:
                raise ContractError("ambiguous_symbol")
            if found:
                key = found[0]["key"]
                event = "first_seen" if position == 0 else "added"
                rows.append(_moment(commit, event, index.symbols[key]))
            continue
        before = indexes[position - 1]
        if key in index.symbols:
            a, b = before.symbols[key], index.symbols[key]
            if (a["digest"], a["cfg"]) != (b["digest"], b["cfg"]):
                seen = "interface_changed" if a["signature"] != b["signature"] else "changed"
                rows.append(_moment(commit, seen, b))
            elif a["path"] != b["path"]:
                rows.append(_moment(commit, "file_moved", b))
            continue
        options = [
            row for row in compare(before, index)["rename_candidates"]
            if row["from"] == key
        ]
        if len(options) == 1 and options[0]["unique"]:
            key = options[0]["to"]
            rows.append(_moment(commit, "renamed", index.symbols[key]))
        else:
            rows.append({"commit": commit, "event": "deleted", "symbol": key, "path": None, "span": None})
            key = None
    return rows


def _moment(commit: str, event: str, symbol: dict[str, Any]) -> dict[str, Any]:
    return {"commit": commit, "event": event, "symbol": symbol["key"], "path": symbol["path"],
            "span": symbol["span"]}
