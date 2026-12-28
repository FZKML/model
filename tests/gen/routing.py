"""Routing fixtures from mock arms. They describe no real model."""

from routing import compare, matrix
from routing.portfolio import candidates, proposal
from routing.specialists import evaluation, selection, specialists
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
    chosen = selection(specialists(), proposal(), candidates(), created_at=T0, policy_epoch=0)
    planned = evaluation(specialists(), seed=1, tasks=1, created_at=T0, policy_epoch=0)
    picked, promoted, blind = copy(chosen), copy(planned), copy(planned)
    picked["payload"]["selected"] = "qwen3-coder-next"
    promoted["payload"]["eligible_for_promotion"] = True
    blind["payload"]["specialists"][0]["protected"] = "AVAILABLE"
    files = {
        "valid/plan.json": plan,
        "valid/result-mock.json": result,
        "valid/matrix-nothing-accepted.json": empty,
        "invalid/schema_violation--result-accepts-itself.json": reseal(accepted),
        "invalid/schema_violation--matrix-omits-a-role.json": reseal(short),
        "invalid/schema_violation--arm-without-weights-digest.json": reseal(loose),
        "valid/selection.json": chosen,
        "valid/evaluation.json": planned,
        "invalid/schema_violation--selection-picks-a-model.json": reseal(picked),
        "invalid/schema_violation--evaluation-allows-promotion.json": reseal(promoted),
        "invalid/schema_violation--evaluation-claims-a-protected-benchmark.json": reseal(blind),
    }
    return {name: encode(record) for name, record in files.items()}
