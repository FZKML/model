"""Reviewer record fixtures. Well formed, synthetic, and never a real appointment."""

from reviewer_support import IDS, REVIEW, ReviewWorld
from support import copy, encode, reseal
from trust_support import T0, T1


def build() -> dict[str, bytes]:
    world = ReviewWorld()
    vacant = world.register.status(T0)
    world.ready()
    uncovered = world.register.qualify(REVIEW, T0)
    decision = world.decision()["record"]
    world.register.decide(world.decision(), T1)
    approved = world.register.qualify(REVIEW, T1)
    world.register.supersede(world.notice(), T1)
    replaced = world.register.qualify(REVIEW, T1)
    old = copy(world.appointment("rights_expert", capacity="maintainer", competence=[])["record"])
    old["payload"]["schema_version"] = "1.0.0"
    del old["payload"]["scopes"]
    before = copy(approved)
    before["payload"]["schema_version"] = "1.0.0"
    for key in ("superseded", "separation"):
        del before["payload"][key]
    for row in before["payload"]["domains"]:
        del row["uncovered"]
    files = {
        "valid/appointment-1-0.json": reseal(old),
        "valid/qualification-1-0.json": reseal(before),
        "valid/qualification-evidence-replaced.json": replaced,
        "valid/evidence-replaced.json": world.notice()["record"],
        "valid/decision-some-paths.json": world.decision(
            schema_version="1.1.0", paths=["src/verifier/decide.py"])["record"],
        "valid/appointment.json": world.appointment("rights_expert")["record"],
        "valid/conflict.json": world.conflict("reviewer", "agent")["record"],
        "valid/decision.json": decision,
        "valid/qualification-uncovered.json": uncovered,
        "valid/qualification-approved.json": approved,
        "valid/status-every-role-unfilled.json": vacant,
    }
    world.close()
    named = copy(vacant)
    named["payload"]["roles"][0]["reviewer"] = IDS["reviewer"]
    forever = copy(files["valid/appointment.json"])
    del forever["payload"]["expires_at"]
    model = copy(decision)
    model["payload"]["basis"] = "model_approval"
    files |= {
        "invalid/unknown_field--status-names-a-reviewer.json": reseal(named),
        "invalid/schema_violation--appointment-without-expiry.json": reseal(forever),
        "invalid/schema_violation--unknown-basis.json": reseal(model),
    }
    return {name: encode(record) for name, record in files.items()}
