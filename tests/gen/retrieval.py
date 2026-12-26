"""Context pack and trace fixtures (#17)."""

from retrieval_support import OPEN, Desk
from support import ACTOR, copy, encode, reseal
from trust_support import T1

from retrieval import check_answer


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

    text = pack["payload"]["passages"][0]["text"]
    checked = check_answer(pack, {"statements": [
        {"text": "It says so.", "claims": "reported", "citations": [{"passage": 0, "quote": text}]},
        {"text": "It is proven for 512 bits.", "claims": "verified", "citations": [{"passage": 0, "quote": text}]},
        {"text": "Everybody knows.", "claims": "reported", "citations": []},
    ]}, actor=ACTOR, now=T1)
    approved = copy(checked)
    approved["payload"]["approved"] = True

    return {
        "valid/pack.json": encode(pack),
        "valid/pack-abstained.json": encode(empty),
        "valid/answer-check.json": encode(checked),
        "invalid/unknown_field--answer-check-approves.json": encode(reseal(approved)),
        "valid/trace.json": encode(desk.service.traces[0]),
        "invalid/schema_violation--text-as-instruction.json": broken("instruction"),
        "invalid/schema_violation--branch-citation.json": broken("branch"),
        "invalid/schema_violation--no-limitation.json": broken("limits"),
        "invalid/unknown_field--hidden-count.json": broken("count"),
    }
