"""Context packs and traces, version 1.1.0, from a search by meaning (#167)."""

from semantic_support import Judge, World
from support import copy, encode, reseal

from semantic_retrieval import Unavailable


def build() -> dict[str, bytes]:
    world = World(reranker=Judge())
    text = "Which ceiling applies to a vombat?"
    pack = world.ask(text)
    world.embedder.fail = Unavailable()
    fallen = world.ask("How are seeds wiped?")

    def broken(change: str) -> bytes:
        record = copy(pack)
        search = record["payload"]["search"]
        if change == "hosted":
            search["models"][0]["placement"] = "hosted"
        elif change == "real":
            search["models"][0]["synthetic"] = False
        elif change == "silent":
            del search["downgraded"]
        elif change == "found":
            record["payload"]["passages"][0]["found_by"] = "guess"
        else:
            search["barred_candidates"] = 1
        return encode(reseal(record))

    return {
        "valid/pack.json": encode(pack),
        "valid/pack-words-only.json": encode(fallen),
        "valid/trace.json": encode(world.service.traces[0]),
        "invalid/schema_violation--hosted-model.json": broken("hosted"),
        "invalid/schema_violation--real-model.json": broken("real"),
        "invalid/schema_violation--silent-downgrade.json": broken("silent"),
        "invalid/schema_violation--unknown-way.json": broken("found"),
        "invalid/unknown_field--barred-count.json": broken("count"),
    }
