"""Verdict record fixtures, one per outcome."""

from support import copy, encode, reseal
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
    }
    world.close()
    grants = copy(passed)
    grants["payload"]["authority"] = "MERGE"
    verdict = copy(evidence[0]["record"])
    verdict["payload"]["verdict"] = "PASS"
    files |= {
        "invalid/schema_violation--decision-grants-authority.json": reseal(grants),
        "invalid/unknown_field--evidence-judges-itself.json": reseal(verdict),
    }
    return {name: encode(record) for name, record in files.items()}
