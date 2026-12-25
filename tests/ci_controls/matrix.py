"""Run the cases and record each control separately."""

from collections.abc import Collection
from pathlib import Path
from typing import Any

from fzkml_common import Record, canonical, seal, sha256

from .cases import CASES, CONTROLS, observe
from .interface import Subject

HERE = Path(__file__).parent


def _describe(value: Any) -> str:
    return sha256(canonical(value))


def suite_digest() -> str:
    """Changes whenever a case or the interface changes."""
    files = ("cases.py", "interface.py", "matrix.py")
    return _describe({name: sha256((HERE / name).read_bytes()) for name in files})


def run(subject: Subject, only: Collection[str] = tuple(CONTROLS)) -> list[dict[str, Any]]:
    results: dict[str, list[dict[str, Any]]] = {control: [] for control in only}
    for case in CASES:
        if case.control not in only:
            continue
        seen = observe(case, subject)
        status = "NOT_ASSESSED" if seen is None else "PASSED" if seen == case.expected else "FAILED"
        results[case.control].append({
            "id": case.id, "valid": case.valid, "input": _describe(case.given),
            "expected": _describe(case.expected), "observed": None if seen is None else _describe(seen),
            "status": status,
        })
    controls = []
    for control in results:
        found = {item["status"] for item in results[control]}
        controls.append({
            "id": control, "name": CONTROLS[control], "cases": results[control],
            # One failure fails the control. One missing case leaves it open.
            "status": next(item for item in ("FAILED", "NOT_ASSESSED", "PASSED") if item in found),
        })
    return controls


def matrix(
    subject: Subject, *, created_at: str, source: dict[str, str] | None, policy_epoch: int = 0
) -> Record:
    """Seal the results. The outcome is FAIL or NO_DECISION: acceptance belongs to #24."""
    controls = run(subject)
    reasons = {f"{item['id']}_{item['status'].lower()}" for item in controls if item["status"] != "PASSED"}
    failed = any(item["status"] == "FAILED" for item in controls)
    return seal(
        kind="verdict.control_matrix", subject_id=f"verification:int-ci24:{subject.name}",
        payload={
            "schema_version": "1.0.0", "subject": source, "suite": suite_digest(), "controls": controls,
            "limitations": [
                "Synthetic inputs, offline. No real GitHub run, token or artifact was used.",
                "An adapter connects the collector to the cases and must itself be reviewed.",
            ],
            "independent_acceptance": "NOT_OBTAINED",
        },
        purpose="evaluation", actor={"id": "tool:ci_controls", "role": "evaluator"},
        policy_epoch=policy_epoch, created_at=created_at,
        outcome="FAIL" if failed else "NO_DECISION",
        reasons=reasons or {"all_controls_passed", "acceptance_not_obtained"},
        invalidated_by=["adapter_changed", "source_commit_changed", "suite_changed"],
    )
