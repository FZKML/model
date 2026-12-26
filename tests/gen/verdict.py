"""Verdict record fixtures, one per outcome."""

from ci_controls.interface import Subject
from ci_controls.matrix import matrix

from support import NOW, copy, encode, reseal
from verdict_support import VerdictWorld


def build() -> dict[str, bytes]:
    world = VerdictWorld()
    evidence = world.complete()
    passed = world.judge(evidence)
    failed = world.judge([world.evidence(conclusion="failure"), evidence[1]])
    undecided = world.judge(evidence, inventory=world.inventory(evidence, truncated=True), review=None)
    files = {
        "valid/policy.json": world.policy["record"],
        "valid/evidence.json": evidence[0]["record"],
        "valid/inventory.json": world.inventory(evidence)["record"],
        "valid/decision-pass.json": passed,
        "valid/decision-fail.json": failed,
        "valid/decision-no-decision.json": undecided,
        "valid/control-matrix-no-collector.json": matrix(Subject(), created_at=NOW, source=None),
    }
    world.close()
    before = copy(passed)
    before["payload"]["schema_version"] = "1.0.0"
    for name in ("evidence", "shared_control", "collector"):
        del before["payload"][name]
    files["valid/decision-1-0.json"] = reseal(before)
    grants = copy(passed)
    grants["payload"]["authority"] = "MERGE"
    verdict = copy(evidence[0]["record"])
    verdict["payload"]["verdict"] = "PASS"
    dropped = copy(files["valid/control-matrix-no-collector.json"])
    dropped["payload"]["controls"].pop()
    accepted = copy(files["valid/control-matrix-no-collector.json"])
    accepted["payload"]["independent_acceptance"] = "OBTAINED"
    files |= {
        "invalid/schema_violation--control-matrix-with-eleven.json": reseal(dropped),
        "invalid/schema_violation--control-matrix-accepts-itself.json": reseal(accepted),
        "invalid/schema_violation--decision-grants-authority.json": reseal(grants),
        "invalid/unknown_field--evidence-judges-itself.json": reseal(verdict),
    }
    return {name: encode(record) for name, record in files.items()}
