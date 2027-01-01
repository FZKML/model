"""Deterministic plan and trace fixtures for the single-checkpoint interface."""

from support import copy, encode, reseal
from unified_support import Lab, cases


def build() -> dict[str, bytes]:
    lab = Lab()
    try:
        name, stages = next(cases())
        plan = lab.plan(name, stages)
        observed = lab.tool_results(stages)
        # Retain proofs for a partial trace without storing any prompt or reply text.
        observed["combine"] = lab.generate(plan, stages[2], observed)
        trace = lab.trace(plan, "one_checkpoint", observed)
        alternate = copy(plan)
        alternate["payload"]["stages"][0]["model"] = plan["payload"]["model"]
        promoted = copy(trace)
        promoted["payload"]["eligible_for_promotion"] = True
        missing = copy(plan)
        del missing["payload"]["stages"][0]["domain"]
        return {
            "valid/plan.json": encode(plan),
            "valid/partial-trace.json": encode(trace),
            "invalid/unknown_field--stage-model.json": encode(reseal(alternate)),
            "invalid/schema_violation--promoted-trace.json": encode(reseal(promoted)),
            "invalid/schema_violation--missing-domain.json": encode(reseal(missing)),
        }
    finally:
        lab.close()
