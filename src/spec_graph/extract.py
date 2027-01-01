"""Read typed facts out of pinned files.

A rule is a pattern that must match exactly once. The value is parsed from the matched text, never
asserted by the rule, so a changed constant shows up as a changed fact. Zero matches, two matches or
text the rule cannot interpret all become explicit unknown nodes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from fzkml_common import ContractError, sha256

from .graph import REQUIRED, Edge, Graph, Node, RELATION, node_digest

Value = dict[str, Any]


class Entry(Protocol):
    @property
    def path(self) -> str: ...
    @property
    def oid(self) -> str: ...


class Source(Protocol):
    """The part of ``repo_index.source.Source`` used here."""

    repo_id: str
    commit: str
    tree: str
    entries: tuple[Any, ...]

    def blob(self, oid: str) -> bytes: ...


@dataclass(frozen=True)
class Contract:
    id: str
    path: str
    version: str  # A pattern with one group.


@dataclass(frozen=True)
class Rule:
    contract: str
    about: str
    name: str
    path: str
    pattern: str
    value: Callable[[re.Match[str]], Value]
    role: str | None = None
    standing: str = "normative"
    covers: tuple[str, ...] = ()  # For checks: the subjects the test exercises.

    @property
    def id(self) -> str:
        return f"{self.contract}:{self.name}/{self.about}"


@dataclass(frozen=True)
class Obligation:
    contract: str
    name: str
    statement: str
    depends: tuple[str, ...] = ()
    discharged: tuple[tuple[str, str], ...] = field(default=())  # (node id, method)

    @property
    def id(self) -> str:
        return f"{self.contract}:obligation/{self.name}"


def _unknown(rule: Rule, reason: str) -> Node:
    return {
        "id": rule.id,
        "contract": rule.contract,
        "about": rule.about,
        "standing": "observation",
        "role": None,
        "value": {
            "type": "unknown",
            "reason": reason,
            "statement": f"No usable statement about {rule.about} was read from {rule.path}.",
        },
        "cite": None,
    }


def _node(rule: Rule, text: str) -> Node:
    found = list(re.finditer(rule.pattern, text, re.S | re.M))
    if len(found) != 1:
        return _unknown(rule, "ambiguous" if found else "not_found")
    try:
        value = rule.value(found[0])
    except (ValueError, KeyError):
        return _unknown(rule, "unrecognized")
    first = text.count("\n", 0, found[0].start()) + 1
    span = found[0].group(0)
    return {
        "id": rule.id,
        "contract": rule.contract,
        "about": rule.about,
        "standing": "code" if rule.role else rule.standing,
        "role": rule.role,
        "value": value,
        "cite": {
            "path": rule.path,
            "start": first,
            "end": first + span.rstrip("\n").count("\n"),
            "span_digest": sha256(span.encode()),
        },
    }


def build(
    source: Source,
    contracts: Iterable[Contract],
    rules: Iterable[Rule],
    obligations: Iterable[Obligation] = (),
    unknowns: Iterable[tuple[str, str, str]] = (),
) -> Graph:
    """Facts at one commit, with an edge wherever code states the same value as the rule."""
    blobs = {entry.path: entry.oid for entry in source.entries}
    texts: dict[str, str] = {}

    def read(path: str) -> str:
        if path not in texts:
            try:
                texts[path] = source.blob(blobs[path]).decode()
            except KeyError:
                return ""
            except UnicodeDecodeError:
                raise ContractError("not_utf8", "source file") from None
        return texts[path]

    heads = []
    for item in contracts:
        version = re.findall(item.version, read(item.path))
        if len(version) != 1:
            raise ContractError("contract_not_found")
        digest = sha256(texts[item.path].encode())
        heads.append({"id": item.id, "version": version[0], "path": item.path, "digest": digest, "accepted_digest": digest})

    rules = list(rules)
    nodes = {rule.id: _node(rule, read(rule.path)) for rule in rules}
    if len(nodes) != len(rules):
        raise ContractError("duplicate_node")
    covers = {rule.id: rule.covers for rule in rules}
    pairs: list[tuple[str, str, str, str | None]] = []
    norms = [n for n in nodes.values() if n["standing"] == "normative" and n["value"]["type"] in REQUIRED]
    for node in nodes.values():
        for norm in norms:
            if node["role"] is None or node["contract"] != norm["contract"]:
                continue
            same = node["about"] == norm["about"] and node["value"] == norm["value"]
            if same or (node["value"]["type"] == "check" and norm["about"] in covers[node["id"]]):
                pairs.append((RELATION[node["role"]], node["id"], norm["id"], None))

    premises: dict[tuple[str, str], list[str]] = {}
    for rule in rules:
        if (rule.role is None and rule.standing == "normative"
                and nodes[rule.id]["value"]["type"] in (*REQUIRED, "unknown")):
            premises.setdefault((rule.contract, rule.about), []).append(rule.id)
    for item in obligations:
        nodes[item.id] = {
            "id": item.id, "contract": item.contract, "about": item.name, "standing": "normative",
            "role": None, "value": {"type": "obligation", "statement": item.statement}, "cite": None,
        }
        for about in dict.fromkeys(item.depends):
            key = (item.contract, about)
            if key not in premises:
                missing = f"{item.contract}:unknown/premise/{about}"
                if missing in nodes:
                    raise ContractError("duplicate_node")
                nodes[missing] = {
                    "id": missing, "contract": item.contract, "about": about, "standing": "normative",
                    "role": None, "cite": None,
                    "value": {"type": "unknown", "reason": "not_modelled",
                              "statement": "The obligation names a premise with no normative rule."},
                }
                premises[key] = [missing]
            pairs.extend(("depends_on", item.id, premise, None) for premise in premises[key])
        for source_id, method in item.discharged:
            # A test or argument that was not found discharges nothing.
            if nodes[source_id]["value"]["type"] != "unknown":
                pairs.append(("discharges", source_id, item.id, method))
    for contract, name, statement in unknowns:
        key = f"{contract}:unknown/{name}"
        nodes[key] = {
            "id": key, "contract": contract, "about": name, "standing": "observation", "role": None,
            "value": {"type": "unknown", "reason": "not_established", "statement": statement},
            "cite": None,
        }

    digests = {key: node_digest(node) for key, node in nodes.items()}
    edges: list[Edge] = [
        {
            "relation": relation, "from": start, "from_digest": digests[start],
            "to": end, "to_digest": digests[end], "method": method,
        }
        for relation, start, end, method in sorted(pairs, key=lambda p: p[:3])
    ]
    return Graph({
        "schema_version": "1.0.0",
        "source": {"repository": source.repo_id, "commit": source.commit, "tree": source.tree},
        "contracts": sorted(heads, key=lambda h: h["id"]),
        "files": [{"path": p, "digest": sha256(t.encode())} for p, t in sorted(texts.items())],
        "nodes": [nodes[key] for key in sorted(nodes)],
        "edges": edges,
    })
