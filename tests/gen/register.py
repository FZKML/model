"""Synthetic register profile, plan and public report (#4)."""

from register_support import confirmed, plan, profile, register, staging
from support import ACTOR, NOW, copy, encode, reseal

from fzkml_common import seal
from recovery.batches import row_digest
from register import report, retraction, retraction_report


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
    blocked = report(plan(unconfirmed, staging(), [register()], owner=None))
    layout_record = _record("register.profile", layout)
    short, claimed = copy(layout_record), copy(layout_record)
    short["payload"]["tabs"].pop()
    claimed["payload"]["owner_confirmation"]["statement"] = None
    owner = confirmed(layout, version=5)
    statement = _record("register.confirmation", {
        "schema_version": "1.0.0", "register_id": owner.register_id, "version": owner.version,
        "layout": owner.layout, "expires_at": "2030-01-20T00:00:00Z",
    }, outcome="PASS")
    forever = copy(statement)
    del forever["payload"]["expires_at"]
    held = register(rows={**register().rows, "Synthetic tab 01": {"table_1-0-0": staging()["table_1"][0]}})
    taken = retraction(layout, [("table_1", "table_1-0-0")], [held], {
        ("table_1", "table_1-0-0"): row_digest(staging()["table_1"][0])}, confirmed(layout))
    counted = _record("register.retraction_report", retraction_report(taken))
    keyed = copy(counted)
    keyed["payload"]["keys"] = ["table_1-0-0"]
    return {
        "valid/retraction.json": encode(_record("register.retraction", taken)),
        "valid/retraction-report.json": encode(counted),
        "invalid/unknown_field--retraction-report-with-keys.json": encode(reseal(keyed)),
        "valid/confirmation.json": encode(statement),
        "invalid/schema_violation--confirmation-without-an-end.json": encode(reseal(forever)),
        "valid/profile.json": encode(layout_record),
        "valid/plan.json": encode(_record("register.plan", plan(layout, small, [register()]))),
        "valid/report-blocked.json": encode(
            _record("register.report", blocked, outcome="NO_DECISION", reasons=blocked["blockers"])
        ),
        "invalid/schema_violation--27-tabs.json": encode(reseal(short)),
        "invalid/schema_violation--confirmed-without-statement.json": encode(reseal(claimed)),
    }
