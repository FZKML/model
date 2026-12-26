"""Exposed tasks as regression checks. Their results can never be scored for a level."""

from collections.abc import Mapping

from fzkml_common import ContractError, Record, reference, seal, verify

EXPOSURE = "eval_request.exposure"
REGRESSION = "eval_request.regression"


def regression(
    exposure: Record, results: Mapping[int, bool | None], *, build: str, created_at: str, before: Record | None = None,
) -> Record:
    """Seal one pass over an exposed set. ``results`` maps each task number to passed, failed or not run.

    The scorecard (#38) accepts only a receipt of a blind run, and this is another kind of record. It
    has no field for a percentage, a task name or an answer.
    """
    verify(exposure)
    if exposure["envelope"]["kind"] != EXPOSURE:
        raise ContractError("not_exposed")
    body = exposure["payload"]
    if set(results) != set(range(1, body["tasks"] + 1)) or not all(
        value is None or isinstance(value, bool) for value in results.values()
    ):
        raise ContractError("incomplete_results")
    failed = {number for number, passed in results.items() if passed is False}
    unrun = {number for number, passed in results.items() if passed is None}
    broken: list[int] | None = None
    inputs = [reference("exposure", exposure)]
    if before is not None:
        verify(before)
        old = before["payload"]
        if before["envelope"]["kind"] != REGRESSION or old["exposure"] != exposure["envelope"]["digest"]:
            raise ContractError("not_comparable")
        inputs.append(reference("before", before))
        # A check that is no longer run has not been kept.
        broken = sorted((failed | unrun) - set(old["failed"]) - set(old["not_run"]))
    worse = bool(broken) if broken is not None else bool(failed)
    return seal(
        kind=REGRESSION, subject_id=f"regression:{body['set']}",
        payload={
            "schema_version": "1.0.0", "set": body["set"], "exposure": exposure["envelope"]["digest"],
            "build": build, "tasks": body["tasks"], "failed": sorted(failed), "not_run": sorted(unrun),
            "newly_broken": broken, "permitted_use": "regression_only",
        },
        purpose="evaluation", actor={"id": "evaluator:regression", "role": "producer"},
        policy_epoch=exposure["envelope"]["policy_epoch"], created_at=created_at, inputs=inputs,
        outcome="FAIL" if worse else "NO_DECISION",
        reasons=["regression_found" if worse else "exposed_tasks_prove_nothing_new"],
        invalidated_by=["component_changed", "input_changed"],
    )
