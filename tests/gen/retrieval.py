"""Context pack and trace fixtures (#17)."""

from retrieval_support import OPEN, Desk
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    desk = Desk()
    desk.allow(OPEN)
    access = desk.access()
    pack = desk.ask(access, "What happens when an addition overflows?")
    empty = desk.ask(access, "Who repaired the harbour crane?")

    def broken(change: str) -> bytes:
        record = copy(pack)
        passage = record["payload"]["passages"][0]
        if change == "instruction":
            passage["treat_as"] = "instruction"
        elif change == "branch":
            passage["citation"]["commit"] = "main"
        elif change == "limits":
            passage["limitations"] = []
        else:
            record["payload"]["hidden_results"] = 3
        return encode(reseal(record))

    return {
        "valid/pack.json": encode(pack),
        "valid/pack-abstained.json": encode(empty),
        "valid/trace.json": encode(desk.service.traces[0]),
        "invalid/schema_violation--text-as-instruction.json": broken("instruction"),
        "invalid/schema_violation--branch-citation.json": broken("branch"),
        "invalid/schema_violation--no-limitation.json": broken("limits"),
        "invalid/unknown_field--hidden-count.json": broken("count"),
    }
