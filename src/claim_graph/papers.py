"""Read a literature catalogue (#15) into a claim graph. A paper is recorded and supports nothing."""

from typing import Any

from fzkml_common import ContractError, canonical, sha256
from literature import Catalogue, compare, standing
from literature.transfer import Read

from .graph import Edge, Graph, Node, edge, node
from .scope import Scope, scope

_FIELD = {
    "zero_knowledge_proofs": "security",
    "secure_aggregation": "security",
    "cryptographic_assumptions": "security",
    "privacy_accounting": "privacy",
}
_WITHDRAWN = ("source_withdrawn", "relies_on_withdrawn", "related_version_withdrawn")


def _property(result: dict[str, Any]) -> str:
    """A measurement is empirical whatever its field: timing a proof says nothing about security."""
    if result["nature"] in ("definition", "measurement"):
        return {"definition": "definition", "measurement": "empirical"}[result["nature"]]
    return _FIELD.get(result["field"], "mathematical")


def load_papers(catalogue: Catalogue, read: Read, *, recorded_by: str) -> tuple[list[Node], list[Edge]]:
    """Nodes and edges to put beside runs, reviews and Core's claims in one ``Graph``.

    Three kinds of proposition stay apart: ``result:`` is what a paper claims, ``assertion:`` that some
    code does what the paper describes. What was measured here is an observation that others add.
    """
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []

    def add(item: Node) -> Node:
        return nodes.setdefault(item["id"], item)

    def assumption(version: dict[str, Any], key: str) -> Node:
        [found] = [entry for entry in version["assumptions"] if entry["id"] == key]
        name = f"assumption:{version['id']}:{key}"
        return add(node(name, "assumption", version["date"], sha256(canonical(found)), author=recorded_by))

    def about(version: dict[str, Any], result: dict[str, Any]) -> Scope:
        return scope(version["id"], version["date"], result["id"], _property(result), "forall", {"input": None})

    for key, version in catalogue.versions.items():
        digest = sha256(canonical(version))
        for result in version["results"]:
            if "nature" not in result:
                raise ContractError("nature_not_recorded")
            against = standing(catalogue, key, result["id"])
            limits = [f"The source gives this as: {result['nature']}.", *version["limitations"]]
            if against:
                limits.append("Recorded against it: " + ", ".join(against) + ".")
            told = add(node(
                f"source:{key}:{result['id']}", "research_source", version["date"], digest, author=recorded_by,
                method="statement", scope=about(version, result), limitations=limits,
                state="withdrawn" if set(against) & set(_WITHDRAWN) else "active",
            ))
            stated = add(node(
                f"result:{key}:{result['id']}", "proposition", version["date"], sha256(canonical(result)),
                author=recorded_by, scope=about(version, result), limitations=limits,
            ))
            edges.append(edge("supports", told, stated))
            edges += [edge("depends_on", stated, assumption(version, name)) for name in result["assumptions"]]

    for key, version in catalogue.versions.items():
        for cited in version["cites"]:
            target = nodes[f"result:{cited['version']}:{cited['result']}"]
            for result in version["results"]:
                own = nodes[f"result:{key}:{result['id']}"]
                if cited["use"] == "relies_on" and own is not target:
                    edges.append(edge("depends_on", own, target))
        for result in version["results"]:
            for row in catalogue.disputes(key, result["id"]):
                if row["scope"] != "separate":
                    edges += [
                        edge("contradicts", nodes[f"source:{row['by']}:{theirs['id']}"],
                             nodes[f"result:{key}:{result['id']}"])
                        for theirs in catalogue.versions[row["by"]]["results"]
                    ]

    for name, link in catalogue.links.items():
        version, place = catalogue.versions[link["version"]], link["implementation"]
        found, digest = compare(catalogue, name, read), sha256(canonical(link))
        code = add(node(
            f"code:{name}", "implementation", place["commit"], sha256(canonical(place)), author=recorded_by,
            state="withdrawn" if {"location_changed", "location_missing"} & set(found.reasons) else "active",
        ))
        of = scope(f"code:{name}", place["commit"], link["result"], "conformance", "forall", {"input": None})
        claim = add(node(
            f"assertion:{name}", "proposition", place["commit"], digest, author=recorded_by, scope=of,
            limitations=[f"{row['status']}: {row['text']}" for row in found.rows if row["status"] != "matched"],
        ))
        stated = nodes[f"result:{link['version']}:{link['result']}"]
        edges += [edge("depends_on", claim, code), edge("depends_on", claim, stated)]
        if any(row["status"] == "violated" for row in found.rows):
            # Someone compared an assumption with the code and it failed. That speaks against the claim.
            seen = add(node(
                f"comparison:{name}", "observation", place["commit"], digest, author=recorded_by,
                method="analysis", outcome="FAIL", scope=of,
            ))
            edges.append(edge("contradicts", seen, claim))
    Graph(nodes.values(), edges)  # Refuses what does not fit, before anyone adds to it.
    return list(nodes.values()), edges
