"""Synthetic register profile, plan and public report (#4)."""

from register_support import profile, register, staging
from support import ACTOR, NOW, copy, encode, reseal

from fzkml_common import seal
from register import plan, report


def _record(kind: str, payload: dict, **changes) -> dict:
    return seal(
        kind=kind,
        subject_id="synthetic:" + kind,
        payload=payload,
        purpose="governance",
        actor=ACTOR,
        policy_epoch=0,
        created_at=NOW,
        invalidated_by=["batch_changed", "register_changed"],
        **changes,
    )


def build() -> dict[str, bytes]:
    layout = profile()
    small = {name: rows[:1] for name, rows in staging().items()}
    unconfirmed = profile(owner_confirmation={"confirmed": False, "statement": None})
    blocked = report(plan(unconfirmed, staging(), [register()]))
    layout_record = _record("register.profile", layout)
    short, claimed = copy(layout_record), copy(layout_record)
    short["payload"]["tabs"].pop()
    claimed["payload"]["owner_confirmation"]["statement"] = None
    return {
        "valid/profile.json": encode(layout_record),
        "valid/plan.json": encode(_record("register.plan", plan(layout, small, [register()]))),
        "valid/report-blocked.json": encode(
            _record("register.report", blocked, outcome="NO_DECISION", reasons=blocked["blockers"])
        ),
        "invalid/schema_violation--27-tabs.json": encode(reseal(short)),
        "invalid/schema_violation--confirmed-without-statement.json": encode(reseal(claimed)),
    }
