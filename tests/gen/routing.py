"""Routing fixtures from mock arms. They describe no real model."""

from routing import compare, matrix
from routing_support import grades, sealed, trials
from support import copy, encode, reseal
from trust_support import T0


def build() -> dict[str, bytes]:
    plan = sealed()
    done = trials(plan)
    result = compare(plan, done, grades(done, {"base": 2, "cand": 7}), created_at=T0)
    empty = matrix({}, created_at=T0, policy_epoch=0)
    accepted, short, loose = copy(result), copy(empty), copy(plan)
    accepted["payload"]["independent_acceptance"] = "OBTAINED"
    short["payload"]["roles"].pop()
    del loose["payload"]["arms"][0]["components"]["weights"]
    files = {
        "valid/plan.json": plan,
        "valid/result-mock.json": result,
        "valid/matrix-nothing-accepted.json": empty,
        "invalid/schema_violation--result-accepts-itself.json": reseal(accepted),
        "invalid/schema_violation--matrix-omits-a-role.json": reseal(short),
        "invalid/schema_violation--arm-without-weights-digest.json": reseal(loose),
    }
    return {name: encode(record) for name, record in files.items()}
