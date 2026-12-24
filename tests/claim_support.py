"""Synthetic claims and evidence."""

from typing import Any

from support import ACTOR
from trust_support import T0, World

from claim_graph import Graph, edge, node, scope
from claim_graph.assess import ACTION, Assessment
from fzkml_common import Record, seal, sha256

AUTHOR, OTHER = "worker:agent", "governance:owner"
R = "r1"


def about(property: str = "arithmetic", quantifier: str = "cases", **parameters: Any) -> dict[str, Any]:
    return scope("synthetic:adder", R, "sum_is_exact", property, quantifier, parameters or {"x": [1, 2]})


def item(name: str, kind: str, content: str = "", author: str = AUTHOR, **more: Any) -> dict[str, Any]:
    return node(f"synthetic:{name}", kind, R, sha256((content or name).encode()), author=author, **more)


def claim(name: str = "claim", of: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    return item(name, "proposition", scope=of or about(), **more)


def run(name: str = "run", of: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    return item(name, "observation", **{"method": "test", "outcome": "PASS", "scope": of or about(), **more})


def sealed(graph: Graph, epoch: int = 0) -> Record:
    return seal(
        kind="claim.graph", subject_id="synthetic:claim-graph", payload=graph.payload,
        purpose="evidence", actor=ACTOR, policy_epoch=epoch, created_at=T0,
    )


def review(world: World, found: Assessment, by: str = "reviewer", **more: Any) -> Any:
    return world.review(by=by, action=ACTION, resource=found.resource, **more)


def chain() -> Graph:
    """Source, claim, assumption, specification, code, fixture, run and an outside rerun."""
    paper = item("paper", "research_source", method="statement", scope=about())
    limit = item("no-overflow", "assumption")
    text = item("spec", "specification", method="specification", scope=about("definition"))
    code, data = item("code", "implementation"), item("cases", "fixture")
    top = claim(limitations=["Two inputs only."])
    first = run()
    again = item("rerun", "reproduction", author=OTHER, method="test", outcome="PASS", scope=about())
    return Graph(
        [paper, limit, text, code, data, top, first, again],
        [
            edge("supports", paper, top), edge("supports", first, top), edge("depends_on", top, limit),
            edge("depends_on", first, code), edge("depends_on", first, data),
            edge("depends_on", code, text), edge("reproduces", again, first),
        ],
    )
