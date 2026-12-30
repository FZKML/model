"""What a change of specification or code means for the rules, their code, tests and obligations."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from fzkml_common import ContractError
from repo_index import Index, dependents

from .graph import Graph, Node, carry, changes, required


def _contracts(old: Graph, new: Graph) -> list[dict[str, Any]]:
    rows = []
    for key in sorted(old.contracts.keys() | new.contracts.keys()):
        a, b = old.contracts.get(key), new.contracts.get(key)
        if a is None or b is None:
            state = "added" if a is None else "removed"
        elif a["digest"] == b["digest"]:
            state = "unchanged"
        else:
            # Readers trust the version. New bytes under the old one mislead them.
            state = "edited_in_place" if a["version"] == b["version"] else "new_version"
        versions = {item["version"] for item in (a, b) if item}
        rows.append({
            "contract": key,
            "before": a and a["version"],
            "after": b and b["version"],
            "state": state,
            # Another contract that names a version was written for that version only.
            "named_by": sorted(
                node["id"] for node in new.nodes.values()
                if node["contract"] != key
                and node["standing"] == "normative"
                and node["value"]["type"] == "parameter"
                and node["value"]["value"] in versions
            ),
        })
    return rows


def _place(node: Node | None, key: str, change: str) -> dict[str, Any]:
    cite = node["cite"] if node else None
    return {
        "node": key,
        "role": node["role"] if node else None,
        "path": cite["path"] if cite else None,
        "line": cite["start"] if cite else None,
        "change": change,
    }


def _obligations(old: Graph, new: Graph, kept: Graph) -> list[dict[str, Any]]:
    """Obligations that were added, dropped or reworded, or that rest on or are met by something else.

    A dropped dependency makes an obligation easier to meet without any rule changing, so it is
    listed even though its new form looks complete.
    """

    def bindings(graph: Graph) -> dict[tuple[str, str], dict[str, set[tuple[str | None, str]]]]:
        found: dict[tuple[str, str], dict[str, set[tuple[str | None, str]]]] = defaultdict(
            lambda: defaultdict(set))
        for edge in graph.payload["edges"]:
            if edge["relation"] == "depends_on":
                found[edge["from"], "dependency"][edge["to"]].add((None, edge["to_digest"]))
            elif edge["relation"] == "discharges":
                found[edge["to"], "discharge"][edge["from"]].add((edge["method"], edge["from_digest"]))
        return found

    previous, current = bindings(old), bindings(new)
    rows = []
    before_nodes, after_nodes = (
        {key: node for key, node in graph.nodes.items() if node["value"]["type"] == "obligation"}
        for graph in (old, new)
    )
    for key in sorted(before_nodes.keys() | after_nodes.keys()):
        before, after = before_nodes.get(key), after_nodes.get(key)
        causes = set()
        if before is None or after is None:
            causes.add("obligation_added" if before is None else "obligation_removed")
        else:
            if before["value"] != after["value"]:
                causes.add("obligation_reworded")
            if old.contracts[before["contract"]]["digest"] != new.contracts[after["contract"]]["digest"]:
                causes.add("obligation_contract_changed")
            for name in ("dependency", "discharge"):
                was, now = previous.get((key, name), {}), current.get((key, name), {})
                if was.keys() - now.keys():
                    causes.add(f"{name}_dropped")
                if now.keys() - was.keys():
                    causes.add(f"{name}_added")
                for target in was.keys() & now.keys():
                    if {digest for _, digest in was[target]} != {digest for _, digest in now[target]}:
                        causes.add(f"{name}_changed")
                    if {method for method, _ in was[target]} != {method for method, _ in now[target]}:
                        causes.add("discharge_method_changed")
            if not causes and old.obligation(key) != new.obligation(key):
                causes.add("obligation_state_changed")
        if causes:
            state = kept.obligation(key) if after else "gone"
            if "discharge_method_changed" in causes:
                state = "stale"
            elif state not in ("gone", "stale"):
                state = new.obligation(key)  # The kept mappings include what no longer meets it.
            rows.append({
                "id": key,
                "causes": sorted(causes),
                "before": before["value"]["statement"] if before else None,
                "after": after["value"]["statement"] if after else None,
                "state": state,
            })
    return rows


def impact(old: Graph, new: Graph) -> dict[str, Any]:
    """Every rule touched between two commits, why, and what has to be read or run again.

    ``status`` is the trace with the old mappings kept, so a rule and its code that changed
    together are ``stale``, not ``linked``. An unlisted rule is one for which nothing that this
    graph reads has changed. The graph does not read everything.
    """
    kept, found = carry(old, new), changes(old, new)
    state = {key: name for name in ("added", "removed", "changed") for key in found[name]}
    for key in found["changed"]:
        before, after = (graph.nodes[key]["value"]["type"] for graph in (old, new))
        if "unknown" in (before, after):  # The text appeared or went, its meaning did not shift.
            state[key] = "found" if before == "unknown" else "lost"
    contracts = {row["contract"]: row for row in _contracts(old, new)}
    rules = []
    for key in sorted(old.nodes.keys() | new.nodes.keys()):
        before, after = old.nodes.get(key), new.nodes.get(key)
        node = after or before
        assert node is not None
        # A rule that can no longer be read turns into an observation. It is still a rule that went.
        rule = next((n for n in (before, after) if n and n["standing"] == "normative" and required(n)), None)
        if rule is None:
            continue
        mapped = {
            edge["from"] for graph in (old, new) for edge in graph.payload["edges"]
            if edge["to"] == key and edge["relation"] != "depends_on"
        }
        # A place that now states something else has lost its edge, not its relevance.
        for graph in (old, new):
            if key in graph.nodes and graph.nodes[key]["standing"] == "normative":
                mapped |= set(graph.conflicts(key))
        contract = contracts[node["contract"]]["state"]
        causes = {f"rule_{state[key]}"} if key in state else set()
        if contract in ("edited_in_place", "new_version"):
            causes.add(f"contract_{contract}")
        for place in mapped & state.keys():
            known = [graph.nodes[place]["role"] for graph in (old, new) if place in graph.nodes]
            causes.add(f"{next(filter(None, known), 'statement')}_{state[place]}")
        if not causes:
            continue
        traced = after is not None and after["standing"] == "normative" and required(after)
        obligations = sorted({
            edge["from"] for graph in (old, new) for edge in graph.payload["edges"]
            if edge["to"] == key and edge["relation"] == "depends_on"
        })
        rules.append({
            "rule": key,
            "causes": sorted(causes),
            "before": before["value"] if before else None,
            "after": after["value"] if after else None,
            "status": kept.trace(key).status if traced else "gone",
            "places": [
                _place(new.nodes.get(p) or old.nodes.get(p), p, state.get(p, "unchanged"))
                for p in sorted(mapped)
            ],
            "obligations": [
                {"id": item, "state": kept.obligation(item)
                 if item in kept.nodes and kept.nodes[item]["value"]["type"] == "obligation" else "gone"}
                for item in obligations
            ],
        })
    return {
        "from": old.payload["source"],
        "to": new.payload["source"],
        "contracts": list(contracts.values()),
        "rules": rules,
        "obligations": _obligations(old, new, kept),
        "limitations": [
            "Only facts that a rule in core.py reads are seen.",
            "Affected means that a mapping must be read again. No test was run.",
        ],
    }


def symbols_at(graph: Graph, index: Index, node_ids: list[str]) -> list[dict[str, Any]]:
    """The innermost code symbol around each cited place, and who refers to it.

    Joins this graph to the index of #13. Both must describe the same commit.
    """
    for name in ("repository", "commit"):
        other = {"repository": "id"}.get(name, name)
        if graph.payload["source"][name] != index.document["repository"][other]:
            raise ContractError("commit_mismatch")
    rows = []
    for key in sorted(set(node_ids)):
        node = graph.nodes.get(key)
        cite = node["cite"] if node else None
        if cite is None:
            continue
        around = [
            symbol for symbol in index.symbols.values()
            if symbol["path"] == cite["path"]
            and symbol["kind"] != "file"
            and symbol["span"][0] <= cite["start"]
            and cite["end"] <= symbol["span"][1]
        ]
        if not around:
            continue
        inner = min(around, key=lambda s: (s["span"][1] - s["span"][0], s["key"]))
        rows.append({
            "node": key,
            "symbol": inner["key"],
            "users": sorted(dependents(index, {inner["key"]}, possible=False) - {inner["key"]}),
            "tests": index.tests_for(inner["key"]),
        })
    return rows
