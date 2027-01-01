"""Literature fixtures (#15). An invented citation graph."""

import literature_support as lit
from support import ACTOR, copy, encode, reseal
from trust_support import T1

from literature import Catalogue, decide


def disputed() -> dict:
    """A result that holds from three clients on, and a paper that says otherwise for the same case."""
    def clients(low: str) -> list[dict]:
        return [{"id": "clients", "text": f"At least {low} clients take part.", "at": lit.at(),
                 "condition": {"quantity": "clients", "relation": "at_least", "values": [low]}}]

    result = {"id": "bound", "text": "The output leaks at most e.", "at": lit.at("3"), "assumptions": ["clients"]}
    against = lit.version(
        "version:against", "work:against", authors=lit.OUTSIDE, assumptions=clients("5"), results=[result],
        cites=[{"version": "version:preprint", "result": "bound", "use": "disputes"}],
    )
    ours = lit.version("version:preprint", assumptions=clients("3"), results=[result])
    checks = [lit.check("clients", observed="3")]
    return lit.payload([ours, against], schema_version="1.1.0", links=[lit.link(comparisons=checks)])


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
    kinds = lit.landscape()
    kinds["links"] = [lit.link(version="version:secure_aggregation", result="main", comparisons=[])]
    unsaid = copy(lit.sealed(kinds))
    del unsaid["payload"]["versions"][0]["results"][0]["nature"]
    pinned = lit.pinned_study()
    return {
        "valid/catalogue-pinned-study.json": encode(lit.sealed(pinned)),
        "valid/transfer-pinned-study.json": encode(transfer(pinned)),
        "valid/catalogue-kinds.json": encode(lit.sealed(kinds)),
        "valid/transfer-kinds.json": encode(transfer(kinds)),
        "invalid/schema_violation--nature-not-said.json": encode(reseal(unsaid)),
        "valid/catalogue.json": encode(lit.sealed(body)),
        "valid/catalogue-disputed.json": encode(lit.sealed(disputed())),
        "valid/transfer-violated-assumption.json": encode(transfer(body)),
        "valid/transfer-title-only.json": encode(transfer(body, "link:title")),
        "valid/transfer-withdrawn-source.json": encode(transfer(withdrawn)),
        "valid/transfer-awaiting-review.json": encode(transfer(lit.payload(links=[lit.link()]))),
        "invalid/schema_violation--rights-asserted.json": encode(reseal(rights)),
        "invalid/schema_violation--unknown-source-class.json": encode(reseal(merged)),
        "invalid/unknown_field--full-text.json": encode(reseal(text)),
    }
