"""Claim graph and decision fixtures (#16)."""

from typing import Any

from claim_support import chain, review, run, sealed
from support import ACTOR, copy, digest, encode, reseal
from trust_support import T0, T1, World

from claim_graph import Graph, accept, assess, edge, qualification

TOP = "synthetic:claim"


def build() -> dict[str, bytes]:
    world, graph = World(), chain()

    def decide(used: Graph, *reviews: Any) -> bytes:
        return encode(accept(used, TOP, reviews=reviews, authority=world.authority, now=T1,
                             record=sealed(used), actor=ACTOR))

    bad = run("bad", outcome="FAIL")
    conflict = Graph([*graph.nodes.values(), bad], [*graph.edges, edge("supports", bad, graph.nodes[TOP])])
    edited = [{**n, "digest": "sha256:" + "e" * 64} if n["id"] == "synthetic:code" else n
              for n in graph.nodes.values()]
    inferred = copy(sealed(graph))
    inferred["payload"]["nodes"][0]["accepted"] = True
    kind = copy(sealed(graph))
    kind["payload"]["nodes"][0]["kind"] = "independent_review"
    library = {"name": "synthetic-library", "version": "1.0.0", "digest": digest("b"), "licence": "none"}
    suite = qualification("synthetic_suite", library, {"asymmetric": ("met", digest("c"))}, actor=ACTOR,
                          now=T0, policy_epoch=0)
    approved = copy(suite)
    approved["payload"]["approved"] = True
    return {
        "valid/signature-qualification-open.json": encode(suite),
        "invalid/unknown_field--suite-approves-itself.json": encode(reseal(approved)),
        "valid/graph.json": encode(sealed(graph)),
        "valid/decision-pass.json": decide(graph, review(world, assess(graph, TOP, T1))),
        "valid/decision-no-review.json": decide(graph),
        "valid/decision-conflict.json": decide(conflict),
        "valid/decision-stale-dependency.json": decide(Graph(edited, graph.edges)),
        "invalid/unknown_field--node-claims-acceptance.json": encode(reseal(inferred)),
        "invalid/schema_violation--review-as-node.json": encode(reseal(kind)),
    }
