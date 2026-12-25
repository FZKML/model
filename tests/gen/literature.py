"""Literature fixtures (#15). An invented citation graph."""

import literature_support as lit
from support import ACTOR, copy, encode, reseal
from trust_support import T1

from literature import Catalogue, decide


def build() -> dict[str, bytes]:
    def transfer(body: dict, name: str = "link:noise") -> dict:
        return decide(Catalogue(body), name, lit.read, record=lit.sealed(body), now=T1, actor=ACTOR,
                      policy_epoch=0)

    body = lit.unsupported()
    withdrawn = {**body, "notices": [lit.notice()]}
    rights = copy(transfer(body))
    rights["payload"]["rights"] = "VERIFIED"
    merged = copy(lit.sealed(body))
    merged["payload"]["versions"][0]["source_class"] = "reviewed"
    text = copy(lit.sealed(body))
    text["payload"]["versions"][0]["full_text"] = "Synthetic."
    return {
        "valid/catalogue.json": encode(lit.sealed(body)),
        "valid/transfer-violated-assumption.json": encode(transfer(body)),
        "valid/transfer-title-only.json": encode(transfer(body, "link:title")),
        "valid/transfer-withdrawn-source.json": encode(transfer(withdrawn)),
        "valid/transfer-awaiting-review.json": encode(transfer(lit.payload(links=[lit.link()]))),
        "invalid/schema_violation--rights-asserted.json": encode(reseal(rights)),
        "invalid/schema_violation--unknown-source-class.json": encode(reseal(merged)),
        "invalid/unknown_field--full-text.json": encode(reseal(text)),
    }
