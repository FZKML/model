"""Decide whether two test runs show that one change repaired one failure."""

from itertools import pairwise
from typing import Any

from fzkml_common import ContractError, Record, sha256

_SAME = ("fixture", "toolchain", "environment", "command")
_BOUNDARIES = ("mock", "container", "microvm", "physical")


def outcomes(evidence: dict[str, Any]) -> dict[str, str]:
    tests = evidence["tests"]
    if any(left["id"] >= right["id"] for left, right in pairwise(tests)):
        raise ContractError("unsorted_set", "tests")
    return {item["id"]: item["outcome"] for item in tests}


def compare(
    before: dict[str, Any], after: dict[str, Any], *, base_tree: str, new_tree: str, targets: list[str]
) -> str:
    """Return ``repair_shown``, or the reason why these runs do not show it."""
    if before["tree"] != base_tree or after["tree"] != new_tree:
        return "evidence_for_another_tree"
    if any(before[name] != after[name] for name in _SAME):
        return "evidence_not_comparable"
    old, new = outcomes(before), outcomes(after)
    if not targets or any(old.get(test) not in ("failed", "error") for test in targets):
        return "failure_not_reproduced"
    if not old.keys() <= new.keys():
        return "test_removed"
    if any(new[test] != "passed" for test in targets):
        return "failure_remains"
    if any(new[test] != "passed" for test, outcome in old.items() if outcome == "passed"):
        return "regression"
    return "repair_shown"


def compare_unchanged(
    before: dict[str, Any], after: dict[str, Any], *, base_tree: str, new_tree: str, exactly: bool
) -> str:
    """Return ``no_regression`` if the same tests do the same on both trees, or the reason why not.

    ``exactly`` also refuses a test that failed before and passes now, because a refactoring changes nothing.
    """
    if before["tree"] != base_tree or after["tree"] != new_tree:
        return "evidence_for_another_tree"
    if any(before[name] != after[name] for name in _SAME):
        return "evidence_not_comparable"
    old, new = outcomes(before), outcomes(after)
    if "passed" not in old.values():
        return "nothing_tested"
    if not old.keys() <= new.keys():
        return "test_removed"
    if any(new[test] != "passed" for test, outcome in old.items() if outcome == "passed"):
        return "regression"
    return "behaviour_changed" if exactly and old != new else "no_regression"


def compare_old_tests(
    before: dict[str, Any], original: dict[str, Any], *, base_tree: str, tree: str, targets: list[str]
) -> str:
    """How the tests as they were do on the proposed code: ``held``, or what they still show."""
    if before["tree"] != base_tree or original["tree"] != tree:
        return "evidence_for_another_tree"
    if any(before[name] != original[name] for name in _SAME):
        return "evidence_not_comparable"
    old, new = outcomes(before), outcomes(original)
    if any(new.get(test) != "passed" for test, outcome in old.items() if outcome == "passed"):
        return "regression"
    if any(new.get(test) != "passed" for test in targets):
        return "failure_remains"
    return "held"


def from_worker(output: bytes, evidence: Record, run: Record | None) -> str:
    """Tie evidence to the worker run that returned it, and say how isolated that run was."""
    if run is None or run["envelope"]["kind"] != "worker.run":
        raise ContractError("evidence_without_run")
    payload = run["payload"]
    if payload["state"] != "SUCCEEDED" or payload["teardown"] != "CLEAN" or not any(
        item["digest"] == sha256(output) and item["kind"] == evidence["envelope"]["kind"]
        for item in payload["outputs"]
    ):
        raise ContractError("evidence_without_run")
    return str(payload["boundary"])


def weakest(*boundaries: str) -> str:
    return min(boundaries, key=_BOUNDARIES.index)
