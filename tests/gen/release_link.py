"""A synthetic OS image, what it consumed, and one upstream change (#41)."""

from typing import Any

from fzkml_common import Record
from support import NOW, digest, encode
from traceability import CORE_ID, edge, graph, impact, node, trace

from .machine import tampered

OS_ID = 2
OLD, NEW, OS_COMMIT = "1" * 40, "2" * 40, "3" * 40
Nodes = dict[str, dict[str, Any]]
Edges = list[dict[str, Any]]


def core(name: str, kind: str, fill: str, revision: str = OLD, **changes: Any) -> dict[str, Any]:
    return node(name, kind, "core", repository_id=CORE_ID, revision=revision, digest=digest(fill),
                **{"status": "MERGED", **changes})


def os_node(name: str, kind: str, fill: str, **changes: Any) -> dict[str, Any]:
    return node(name, kind, "os", repository_id=OS_ID, revision=OS_COMMIT, digest=digest(fill),
                **{"status": "MERGED", **changes})


def parts() -> tuple[Nodes, Edges]:
    nodes = [
        core("core:spec", "spec", "1"), core("core:fixture", "fixture", "2"),
        core("core:crate", "crate", "3", features=["verify"]), core("core:toolchain", "toolchain", "4"),
        os_node("os:image", "image", "5"), os_node("os:toolchain", "toolchain", "6"),
        os_node("os:sbom", "sbom", "7"), os_node("os:attestation", "attestation", "8"),
        os_node("os:review", "review", "9"), os_node("os:parity-claim", "claim", "a"),
        os_node("os:docs-claim", "claim", "b"),
    ]
    edges = [
        edge("core:fixture", "core:spec"), edge("core:crate", "core:spec"), edge("core:crate", "core:toolchain"),
        edge("os:image", "core:crate", ["verify"]), edge("os:image", "core:fixture"),
        edge("os:image", "os:toolchain"), edge("os:sbom", "os:image"), edge("os:attestation", "os:image"),
        edge("os:review", "os:image"), edge("os:parity-claim", "os:review"),
        edge("os:docs-claim", "os:toolchain"),
    ]
    return {item["id"]: item for item in nodes}, edges


def build_graph(nodes: Nodes, edges: Edges, **options: Any) -> Record:
    return graph(nodes.values(), edges, created_at=NOW, subject="synthetic:graph", **options)


def upgraded() -> tuple[Record, Record]:
    nodes, edges = parts()
    before = build_graph(nodes, edges)
    nodes["core:fixture"] = core("core:fixture", "fixture", "c", NEW)
    return before, build_graph(nodes, edges, previous=before)


def complete() -> tuple[Nodes, Edges]:
    """The image with everything a trace asks for."""
    nodes, edges = parts()
    for name, kind, fill in (("lock", "feature_lock", "c"), ("target", "build_target", "d"),
                             ("config", "configuration", "e"), ("scope", "verification_scope", "f")):
        nodes[f"os:{name}"] = os_node(f"os:{name}", kind, fill)
        edges.append(edge("os:image", f"os:{name}"))
    return nodes, edges


def released() -> tuple[Nodes, Edges]:
    nodes, edges = complete()
    nodes["os:v1"] = os_node("os:v1", "release", "9", status="RELEASED")
    nodes["os:image"].update(status="RELEASED", release="os:v1")
    return nodes, edges


def build() -> dict[str, bytes]:
    before, after = upgraded()
    whole = build_graph(*complete())
    found = trace(whole, "os:image", created_at=NOW)
    moving = [{**item, "revision": "main"} for item in before["payload"]["nodes"]]
    return {
        "valid/graph-before.json": encode(before),
        "valid/graph-after.json": encode(after),
        "valid/impact-fixture-change.json": encode(impact(before, after, created_at=NOW)),
        "valid/graph-with-scope.json": encode(whole),
        "valid/trace-development.json": encode(found),
        "valid/trace-released.json": encode(trace(build_graph(*released()), "os:image", created_at=NOW)),
        "invalid/schema_violation--draft-as-standing.json": encode(tampered(found, standing="DRAFT")),
        "invalid/schema_violation--moving-reference.json": encode(tampered(before, nodes=moving)),
    }
