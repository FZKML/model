"""Registration, run, card and claim fixtures. Every number is invented."""

import toy_experiments as toy
from support import ACTOR, NOW, copy, encode, reseal

from experiments import seal_card
from fzkml_common import payload_digest, seal


def _record(kind: str, name: str, payload: dict) -> dict:
    return seal(
        kind=f"experiment.{kind}", subject_id=f"synthetic:experiment:{name}", payload=payload,
        purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
    )


def build() -> dict[str, bytes]:
    item = toy.registration()
    registration = _record("registration", "federation-helps", item)
    good = toy.runs(item)

    def card(runs: list[dict]) -> dict:
        records = [_record("run", f"{r['arm']}:{r['seed']}:{r['attempt']}", r) for r in runs]
        return seal_card(registration, records, actor=ACTOR, created_at=NOW)

    supported = card(good)
    claim = {
        "schema_version": "1.0.0", "card": payload_digest(supported["payload"]),
        "text": "In this synthetic population the federated arm had the lower error.", "endpoint": "error",
        "direction": "better", "sites": list(toy.SITES), "subgroups": [],
        "time": item["population"]["time"]["test"], "about": "this_synthetic_population",
    }
    withdrawal = {
        "schema_version": "1.0.0", "subject": payload_digest(good[0]), "kind": "run",
        "reason": "generator_bug", "at": NOW,
    }
    real, reviewed = copy(registration), copy(supported)
    real["payload"]["synthetic"] = False
    reviewed["payload"]["learning_validity_review"] = "OBTAINED"
    lost = toy.failed(item, "federated", 7)
    return {
        "valid/registration.json": encode(registration),
        "valid/run.json": encode(_record("run", "federated:0:1", toy.run(item, "federated", 0))),
        "valid/run-failed.json": encode(_record("run", "federated:7:1", lost)),
        "valid/card-supported.json": encode(supported),
        "valid/card-null-result.json": encode(card(toy.runs(item, 1))),
        "valid/card-worse.json": encode(card(toy.runs(item, -20))),
        "valid/card-incomplete.json": encode(card([*good[:-1], lost])),
        "valid/claim.json": encode(_record("claim", "helps", claim)),
        "valid/withdrawal.json": encode(_record("withdrawal", "local:0:1", withdrawal)),
        "invalid/schema_violation--real-data.json": encode(reseal(real)),
        "invalid/schema_violation--card-claims-a-review.json": encode(reseal(reviewed)),
    }
