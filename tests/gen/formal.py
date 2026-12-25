"""One mock receipt and conclusion per tool class, over a synthetic finite property."""

import toy_formal as toy
from support import ACTOR, NOW, copy, encode, reseal

from formal import seal_conclusion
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
    return files
