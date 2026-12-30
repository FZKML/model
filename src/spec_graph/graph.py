"""Typed facts, digest-pinned edges, and what a trace through them shows."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256, validate, verify

GRAPH = "spec_graph/graph-1.0.0.json"
Node = dict[str, Any]
Edge = dict[str, Any]

# Which places must state a fact before it counts as linked.
_ALL = ("reference", "implementation", "constraint", "test")
REQUIRED: dict[str, tuple[str, ...]] = {
    "formula": _ALL,
    "rounding": _ALL,
    "scale": ("reference", "implementation", "test"),
    "overflow": ("reference", "implementation", "test"),
    "interval": _ALL,
    "serialization": ("reference", "implementation", "test"),
    "field_encoding": ("reference", "constraint", "test"),
    "parameter": ("reference", "implementation", "test"),
}
RELATION = {
    "reference": "references",
    "implementation": "implements",
    "constraint": "constrains",
    "test": "tests",
}
_WORST = ("contradicted", "stale", "unknown", "linked")
_METHODS = ("exhaustive_test", "sampled_test", "argument")


def node_digest(node: Node) -> str:
    """Identity of what a node says and of the text it cites. Moving the text keeps it."""
    body = {key: value for key, value in node.items() if key != "cite"}
    if node["cite"]:
        body["cite"] = [node["cite"]["path"], node["cite"]["span_digest"]]
    return sha256(b"fzkml.spec_node.v1\n" + canonical(body))


def required(node: Node) -> tuple[str, ...]:
    value = node["value"]
    if value["type"] == "interval" and value["stage"] != "input":
        # A bound on reachable values. Evaluators need not repeat it; constraints must.
        return ("constraint", "test")
    return REQUIRED.get(value["type"], ())


@dataclass(frozen=True)
class Trace:
    node: str
    status: str
    slots: tuple[tuple[str, str, tuple[str, ...]], ...]
    obligations: tuple[tuple[str, str], ...]
    conflicts: tuple[str, ...]
    reasons: tuple[str, ...]


class Graph:
    """A validated graph payload with its indexes."""

    def __init__(self, payload: dict[str, Any]) -> None:
        validate(payload, GRAPH)
        self.payload = payload
        self.contracts = {item["id"]: item for item in payload["contracts"]}
        if len(self.contracts) != len(payload["contracts"]):
            raise ContractError("duplicate_contract")
        files = {item["path"] for item in payload["files"]}
        self.nodes: dict[str, Node] = {}
        for node in payload["nodes"]:
            if node["id"] in self.nodes:
                raise ContractError("duplicate_node")
            self._check_node(node, files)
            self.nodes[node["id"]] = node
        self.digests = {key: node_digest(node) for key, node in self.nodes.items()}
        self._in: dict[str, list[Edge]] = defaultdict(list)
        self._out: dict[str, list[Edge]] = defaultdict(list)
        for edge in payload["edges"]:
            self._check_edge(edge)
            self._in[edge["to"]].append(edge)
            self._out[edge["from"]].append(edge)
        self._facts: dict[tuple[str, str, str], list[Node]] = defaultdict(list)
        for node in self.nodes.values():
            if node["value"]["type"] in REQUIRED and node["standing"] in ("normative", "code"):
                self._facts[node["contract"], node["about"], node["value"]["type"]].append(node)

    def _check_node(self, node: Node, files: set[str]) -> None:
        cite, value = node["cite"], node["value"]
        if (node["standing"] == "code") != (node["role"] is not None):
            raise ContractError("role_mismatch", "code has a role, nothing else does")
        if node["contract"] not in self.contracts:
            raise ContractError("unknown_contract")
        if cite and (cite["end"] < cite["start"] or cite["path"] not in files):
            raise ContractError("invalid_span")
        if value["type"] in REQUIRED and cite is None:
            raise ContractError("uncited_fact")
        if value["type"] == "interval" and value["low"] > value["high"]:
            raise ContractError("empty_interval")

    def _check_edge(self, edge: Edge) -> None:
        """A current edge must fit its endpoints. After a refresh they may have changed or gone."""
        if (edge["method"] is not None) != (edge["relation"] == "discharges"):
            raise ContractError("edge_mismatch", "only discharges has a method")
        if not self._pinned_now(edge):
            return  # Only ever reported as stale.
        source, target = self.nodes[edge["from"]], self.nodes[edge["to"]]
        if edge["relation"] == "depends_on":
            fits = source["value"]["type"] == "obligation"
        elif edge["relation"] == "discharges":
            fits = target["value"]["type"] == "obligation"
        else:
            fits = (
                source["role"] is not None
                and RELATION[source["role"]] == edge["relation"]
                and target["standing"] == "normative"
                and source["contract"] == target["contract"]
                # Code that states a value may only be mapped to a rule with that same value.
                # A check states no value of its own.
                and (source["value"]["type"] == "check" or source["value"] == target["value"])
            )
        if not fits:
            raise ContractError("edge_mismatch", "endpoints")

    def _pinned_now(self, edge: Edge) -> bool:
        return (
            self.digests.get(edge["from"]) == edge["from_digest"]
            and self.digests.get(edge["to"]) == edge["to_digest"]
        )

    @property
    def digest(self) -> str:
        return sha256(canonical(self.payload))

    def edited(self, node_id: str) -> bool:
        contract = self.contracts[self.nodes[node_id]["contract"]]
        return bool(contract["digest"] != contract["accepted_digest"])

    def conflicts(self, node_id: str) -> list[str]:
        """Live facts of the same contract, subject and type that state something else."""
        node = self.nodes[node_id]
        same = self._facts.get((node["contract"], node["about"], node["value"]["type"]), [])
        return sorted(other["id"] for other in same if other["value"] != node["value"])

    def obligation(self, node_id: str) -> str:
        """What addresses an obligation. Present means found in the source, not run and not proved."""
        if node_id not in self.nodes or self.nodes[node_id]["value"]["type"] != "obligation":
            raise ContractError("not_an_obligation")
        done = [edge for edge in self._in[node_id] if edge["relation"] == "discharges"]
        needs = [edge for edge in self._out[node_id] if edge["relation"] == "depends_on"]
        if (self.edited(node_id) or not all(self._pinned_now(edge) for edge in (*done, *needs))
                or any(self.edited(edge["to"]) or self.conflicts(edge["to"]) for edge in needs)
                or any(self.edited(edge["from"]) for edge in done)):
            return "stale"
        if not done:
            return "open"
        if any(self.nodes[edge["to"]]["standing"] != "normative"
               or self.nodes[edge["to"]]["value"]["type"] == "unknown" for edge in needs):
            return "stale"
        methods = {edge["method"] for edge in done}
        return next((f"{method}_present" for method in _METHODS if method in methods), "open")

    def trace(self, node_id: str) -> Trace:
        node = self.nodes.get(node_id)
        if node is None:
            raise ContractError("unknown_node")
        if node["standing"] != "normative" or not required(node):
            raise ContractError("not_traceable", "examples and observations are not rules")
        conflicts, edited = self.conflicts(node_id), self.edited(node_id)
        reasons = {"contract_bytes_changed"} if edited else set()
        slots, findings = [], []
        for slot in required(node):
            edges = [edge for edge in self._in[node_id] if edge["relation"] == RELATION[slot]]
            against = {key for key in conflicts if self.nodes[key]["role"] == slot}
            if against:
                status = "contradicted"
                reasons.add(f"{slot}_states_otherwise")
            elif edges and (edited or not all(self._pinned_now(edge) for edge in edges)):
                status = "stale"
                reasons.add(f"{slot}_mapping_stale")
            elif edges:
                status = "linked"
            else:
                status = "unknown"
                reasons.add(f"{slot}_not_found")
            slots.append((slot, status, tuple(sorted({e["from"] for e in edges} | against))))
            findings.append(status)
        if edited:
            findings.append("stale")
        if conflicts:
            findings.append("contradicted")
        if any(self.nodes[key]["standing"] == "normative" for key in conflicts):
            reasons.add("specification_contradicts_itself")
        obligations = sorted(
            (edge["from"], self.obligation(edge["from"]))
            for edge in self._in[node_id]
            if edge["relation"] == "depends_on"
            and edge["from"] in self.nodes
            and self.nodes[edge["from"]]["value"]["type"] == "obligation"
        )
        return Trace(
            node_id,
            min(findings, key=_WORST.index),
            tuple(slots),
            tuple(obligations),
            tuple(conflicts),
            tuple(sorted(reasons)),
        )

    def traces(self) -> list[Trace]:
        return [
            self.trace(key)
            for key, node in sorted(self.nodes.items())
            if node["standing"] == "normative" and required(node)
        ]

    def uncovered(self) -> dict[str, list[tuple[str, str]]]:
        """What a reader must not assume: broken traces, obligations and known unknowns."""
        kinds: dict[str, list[tuple[str, Node]]] = defaultdict(list)
        for key, node in sorted(self.nodes.items()):
            kinds[node["value"]["type"]].append((key, node))
        return {
            "traces": [(item.node, item.status) for item in self.traces() if item.status != "linked"],
            "obligations": [(key, self.obligation(key)) for key, _ in kinds["obligation"]],
            "unknowns": [(key, node["value"]["reason"]) for key, node in kinds["unknown"]],
        }


def _key(edge: Edge) -> tuple[str, str, str]:
    return edge["relation"], edge["from"], edge["to"]


def carry(old: Graph, new: Graph) -> Graph:
    """The new revision's facts under the old revision's mappings.

    If a rule changes in the specification and in the code together, a fresh build sees two equal
    texts and links them. Nobody has checked that the tests and obligations still fit. So a refresh
    keeps the old pins, and changed facts stay stale until someone accepts a fresh build.
    """
    if old.payload["source"]["repository"] != new.payload["source"]["repository"]:
        raise ContractError("repository_mismatch")
    kept = {_key(edge) for edge in old.payload["edges"]}
    contracts = [
        {**item, "accepted_digest": old.contracts[item["id"]]["accepted_digest"]}
        if item["id"] in old.contracts
        else item
        for item in new.payload["contracts"]
    ]
    added = [edge for edge in new.payload["edges"] if _key(edge) not in kept]
    edges = sorted([*old.payload["edges"], *added], key=_key)
    return Graph({**new.payload, "contracts": contracts, "edges": edges})


def changes(old: Graph, new: Graph) -> dict[str, list[str]]:
    """Changed nodes, and contracts whose bytes changed under an unchanged version."""
    before, after = old.digests, new.digests
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
        "edited_in_place": sorted(
            key
            for key, item in new.contracts.items()
            if key in old.contracts
            and item["version"] == old.contracts[key]["version"]
            and item["digest"] != old.contracts[key]["digest"]
        ),
    }


def seal_trace(graph: Record, node_id: str, *, actor: dict[str, str], created_at: str) -> Record:
    """Record one trace. A link is a mapping, not a verdict, so the outcome is NO_DECISION."""
    if verify(graph)["envelope"]["kind"] != "spec_graph.graph":
        raise ContractError("wrong_kind")
    trace = Graph(graph["payload"]).trace(node_id)
    envelope = graph["envelope"]
    return seal(
        kind="spec_graph.trace",
        subject_id=f"{envelope['subject']['id']}#{node_id}",
        payload={
            "schema_version": "1.0.0",
            "graph": envelope["subject"]["digest"],
            "node": trace.node,
            "status": trace.status,
            "slots": [{"slot": a, "status": b, "nodes": list(c)} for a, b, c in trace.slots],
            "obligations": [{"id": a, "state": b} for a, b in trace.obligations],
            "conflicts": list(trace.conflicts),
            "reasons": list(trace.reasons),
        },
        purpose="evidence",
        actor=actor,
        policy_epoch=envelope["policy_epoch"],
        created_at=created_at,
        inputs=[reference("graph", graph)],
        outcome="NO_DECISION",
        reasons=[f"trace_{trace.status}", *trace.reasons],
        invalidated_by=["contract_bytes_changed", "input_changed", "mapped_text_changed"],
    )
