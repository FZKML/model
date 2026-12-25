"""Claim graph records: typed nodes, digest-pinned edges."""

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from fzkml_common import ContractError, validate

from .scope import METHODS, Scope

Node = dict[str, Any]
Edge = dict[str, Any]

KINDS = (
    "research_source",
    "proposition",
    "assumption",
    "specification",
    "implementation",
    "fixture",
    "observation",
    "reproduction",
)
EVIDENCE = frozenset({"research_source", "specification", "observation", "reproduction"})
RELATIONS = ("supports", "contradicts", "supersedes", "depends_on", "reproduces")


def node(
    id: str,
    kind: str,
    revision: str,
    digest: str,
    *,
    author: str,
    scope: Scope | None = None,
    method: str | None = None,
    outcome: str | None = None,
    state: str = "active",
    expires_at: str | None = None,
    limitations: Iterable[str] = (),
) -> Node:
    return {
        "id": id,
        "kind": kind,
        "revision": revision,
        "digest": digest,
        "author": author,
        "scope": scope,
        "method": method,
        "outcome": outcome,
        "state": state,
        "expires_at": expires_at,
        "limitations": list(limitations),
    }


def edge(relation: str, source: Node, target: Node) -> Edge:
    """Both ends pin the digest that the author of the edge looked at."""
    return {
        "relation": relation,
        "from": source["id"],
        "from_digest": source["digest"],
        "to": target["id"],
        "to_digest": target["digest"],
    }


def _edge_key(item: Edge) -> tuple[str, ...]:
    return tuple(item[name] for name in ("relation", "from", "to", "from_digest", "to_digest"))


class Graph:
    """Validated and normalized. Input order never changes the result."""

    def __init__(self, nodes: Iterable[Node], edges: Iterable[Edge]) -> None:
        items = list(nodes)
        self.nodes = {item["id"]: item for item in sorted(items, key=lambda item: item["id"])}
        if len(self.nodes) != len(items):
            raise ContractError("duplicate_node")
        unique = {_edge_key(item): item for item in edges}
        self.edges = [unique[key] for key in sorted(unique)]
        self.payload = {
            "schema_version": "1.0.0",
            "nodes": list(self.nodes.values()),
            "edges": self.edges,
        }
        validate(self.payload, "claim/graph-1.0.0.json")
        self._into: dict[tuple[str, str], list[Edge]] = defaultdict(list)
        self._out: dict[tuple[str, str], list[Edge]] = defaultdict(list)
        for item in self.nodes.values():
            self._check_node(item)
        for item in self.edges:
            self._check_edge(item)
            self._into[item["relation"], item["to"]].append(item)
            self._out[item["relation"], item["from"]].append(item)

    def into(self, relation: str, target: str) -> list[Edge]:
        return self._into.get((relation, target), [])

    def out(self, relation: str, source: str) -> list[Edge]:
        return self._out.get((relation, source), [])

    @staticmethod
    def _check_node(item: Node) -> None:
        kind, method = item["kind"], item["method"]
        scoped = kind in EVIDENCE or kind == "proposition"
        if (item["scope"] is not None) != scoped or (method is not None) != (kind in EVIDENCE):
            raise ContractError("node_shape", kind)
        if (item["outcome"] is not None) and kind not in ("observation", "reproduction"):
            raise ContractError("node_shape", kind)
        # The kind limits the method, so a paper cannot be entered as a passing test.
        fixed = {"research_source": "statement", "specification": "specification"}
        if (kind in fixed and method != fixed[kind]) or (
            kind in ("observation", "reproduction") and method in fixed.values()
        ):
            raise ContractError("node_shape", kind)
        if method is not None and method not in METHODS:
            raise ContractError("node_shape", kind)

    def _check_edge(self, item: Edge) -> None:
        if item["from"] not in self.nodes or item["to"] not in self.nodes:
            raise ContractError("unknown_node", item["relation"])
        source, target = self.nodes[item["from"]]["kind"], self.nodes[item["to"]]["kind"]
        fits = {
            "supports": source in EVIDENCE | {"proposition"} and target == "proposition",
            "contradicts": source in EVIDENCE | {"proposition"}
            and target in ("proposition", "assumption"),
            "supersedes": source == target,
            "depends_on": target != "research_source" or source == "research_source",
            "reproduces": source == "reproduction" and target == "observation",
        }[item["relation"]]
        if not fits or item["from"] == item["to"]:
            raise ContractError("edge_shape", item["relation"])

    def dependents(self, changed: Iterable[str]) -> set[str]:
        """Everything to reconsider when these nodes change, the nodes included."""
        found: set[str] = set()
        todo = list(changed)
        while todo:
            current = todo.pop()
            if current in found:
                continue
            found.add(current)
            todo += [item["from"] for item in self.into("depends_on", current)]
            for relation in ("supports", "contradicts", "supersedes", "reproduces"):
                todo += [item["to"] for item in self.out(relation, current)]
        return found
