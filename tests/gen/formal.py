"""One mock receipt and conclusion per tool class, over a synthetic finite property."""

import toy_formal as toy
from support import ACTOR, NOW, copy, encode, reseal

from formal import seal_conclusion, seal_portfolio
from fzkml_common import seal


def _record(kind: str, name: str, payload: dict) -> dict:
    return seal(
        kind=kind, subject_id=f"synthetic:formal:{name}", payload=payload, purpose="synthetic_test",
        actor=ACTOR, policy_epoch=0, created_at=NOW,
    )


def build() -> dict[str, bytes]:
    found = toy.graph()
    graph = _record("spec_graph.graph", "graph", found.payload)
    current = {**toy.CURRENT, "target": toy.target(found), "actor": ACTOR, "created_at": NOW}
    files = {}
    for tool in toy.TOOLS:
        item = toy.statement(tool)
        statement = _record("formal.statement", tool, item)
        receipt = _record("formal.receipt", tool, toy.receipt(tool, item))
        files[f"valid/receipt-{tool}.json"] = encode(receipt)
        files[f"valid/conclusion-{tool}.json"] = encode(seal_conclusion(statement, receipt, graph, **current))
        if tool == "lean":
            mapping = _record(
                "formal.correspondence", tool, toy.correspondence(item, reviewer="synthetic:reviewer")
            )
            files["valid/statement.json"] = encode(statement)
            files["valid/correspondence.json"] = encode(mapping)
            files["valid/conclusion-lean-review-cited.json"] = encode(
                seal_conclusion(statement, receipt, graph, correspondence=mapping, **current)
            )
            real, total = copy(receipt), copy(statement)
            real["payload"]["mock"] = False
            total["payload"]["unmodeled"] = []
            files["invalid/schema_violation--receipt-not-a-mock.json"] = encode(reseal(real))
            files["invalid/schema_violation--statement-covers-everything.json"] = encode(reseal(total))
    item, receipt = toy.exact("lean")
    statement, answer = _record("formal.statement", "exact", item), _record("formal.receipt", "exact", receipt)
    done = seal_conclusion(statement, answer, graph, **current)
    every = seal_portfolio([done], graph, actor=ACTOR, created_at=NOW)
    claims, score = copy(done), copy(every)
    claims["payload"]["certifies_implementation"] = True
    score["payload"]["certifies"] = "host.rs"
    return files | {
        "valid/statement-exact.json": encode(statement),
        "valid/receipt-exact.json": encode(answer),
        "valid/portfolio.json": encode(every),
        "invalid/schema_violation--theorem-certifies-code.json": encode(reseal(claims)),
        "invalid/schema_violation--portfolio-certifies-code.json": encode(reseal(score)),
    }
