"""Privacy case and assessment fixtures."""

from support import ACTOR, NOW, copy, encode, reseal
from toy_privacy import case

from fzkml_common import seal
from privacy import seal_assessment


def build() -> dict[str, bytes]:
    def record(payload: dict) -> dict:
        return seal(
            kind="observer.case", subject_id="synthetic:privacy:1", payload=payload,
            purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
        )

    def assessed(payload: dict) -> bytes:
        return encode(seal_assessment(record(payload), actor=ACTOR, created_at=NOW))

    bare, retry = case(), case()
    bare["claim"].update(basis=["secure_aggregation"], mechanism=None, accountant=None)
    retry["reservations"].pop(1)
    vague = copy(record(case()))
    vague["payload"]["claim"]["accountant"].pop("timing")
    return {
        "valid/case.json": encode(record(case())),
        "valid/assessment-consistent.json": assessed(case()),
        "valid/assessment-aggregation-only.json": assessed(bare),
        "valid/assessment-omitted-retry.json": assessed(retry),
        "invalid/schema_violation--accountant-without-timing.json": encode(reseal(vague)),
    }
