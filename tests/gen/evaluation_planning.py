"""Synthetic assessment of an invented evaluation plan (#172)."""

from planning_support import BOUND, cell, plan, records
from support import ACTOR, NOW, copy, encode, reseal

from evaluation_planning import assess, bind
from fzkml_common import seal


def build() -> dict[str, bytes]:
    record = seal(
        kind="evaluation_planning.assessment", subject_id="synthetic:evaluation-plan", purpose="evidence", actor=ACTOR,
        policy_epoch=0, created_at=NOW, outcome="NO_DECISION", reasons=["thresholds_not_accepted"],
        payload=assess([*plan(), cell("routine_fix", 5, source="practice")], budget_tasks=300, minutes_per_task=20),
    )
    ready, granted, answered = copy(record), copy(record), copy(record)
    ready["payload"]["levels"][0]["state"] = "can_be_shown"
    granted["payload"]["grants"] = "l1"
    answered["payload"]["rows"][0]["answer"] = "42"
    bound = bind(**records(), created_at=BOUND)
    named = copy(bound)
    named["payload"]["evaluator"] = "synthetic:person"
    return {
        "valid/binding.json": encode(bound),
        "invalid/unknown_field--binding-that-names-the-evaluator.json": encode(reseal(named)),
        "valid/assessment.json": encode(record),
        "invalid/schema_violation--shown-with-proposed-thresholds.json": encode(reseal(ready)),
        "invalid/schema_violation--assessment-that-grants-a-level.json": encode(reseal(granted)),
        "invalid/unknown_field--assessment-with-an-answer.json": encode(reseal(answered)),
    }
