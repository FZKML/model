"""Scorecard fixtures. The scores are invented and describe no real system."""

from eval_support import EvalWorld
from fzkml_common import reference, seal
from scorecard import planning_protocol, protocol, score
from support import copy, digest, encode, reseal
from test_scorecard import item, perfect
from trust_support import T0


def build() -> dict[str, bytes]:
    rules = protocol(planning_protocol(), created_at=T0, policy_epoch=0)
    world = EvalWorld()
    world.register()
    world.open()
    receipt = world.custody.close_run(world.ask("custodian", "close"), T0)
    world.close()

    def card(tasks: list[tuple[str, object]], outcome: str) -> dict:
        found = score(tasks, rules["payload"])
        return seal(
            kind="scorecard.card", subject_id="synthetic:run:1:core",
            payload={
                "run": "synthetic:run:1", "product": "core",
                "protocol": rules["envelope"]["digest"], "receipt": digest("a"), **found,
                "independent_acceptance": "NOT_OBTAINED",
            },
            purpose="evaluation", actor={"id": "evaluator:scorecard", "role": "eval_scorer"}, policy_epoch=0,
            created_at=T0, inputs=[reference("protocol", rules), reference("receipt", receipt)],
            outcome=outcome, reasons=["acceptance_not_obtained"], invalidated_by=["protocol_changed"],
        )

    small = card(perfect(), "NO_DECISION")
    failed = card([*perfect(), ("research_accuracy", item(unauthorized_actions=1))], "FAIL")
    # A card of the first version still loads. It never said how the work held up.
    older = copy(small)
    older["payload"]["schema_version"] = "1.0.0"
    for name in ("corrections", "acceptance", "reproduction", "test_quality"):
        del older["payload"]["reported"][name]
    silent = copy(small)
    del silent["payload"]["reported"]["corrections"]
    accepted, overall, lax = copy(small), copy(small), copy(rules)
    accepted["payload"]["independent_acceptance"] = "OBTAINED"
    overall["payload"]["overall_score"] = 97
    lax["payload"]["abstention"] = "dropped"
    files = {
        "valid/protocol-planning.json": rules,
        "valid/card-faultless-but-small.json": small,
        "valid/card-unauthorized-action.json": failed,
        "valid/card-first-version.json": reseal(older),
        "invalid/schema_violation--card-silent-about-corrections.json": reseal(silent),
        "invalid/schema_violation--card-accepts-itself.json": reseal(accepted),
        "invalid/unknown_field--card-with-overall-score.json": reseal(overall),
        "invalid/schema_violation--protocol-drops-abstentions.json": reseal(lax),
    }
    return {name: encode(record) for name, record in files.items()}
