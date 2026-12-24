"""Check one independent review. Reviewer eligibility beyond this belongs to #6."""

from typing import Any

from fzkml_common import ContractError

from .authority import Authority, Principal


def verify_review(
    authority: Authority, statement: Any, *, action: str, resource: dict[str, str],
    apart_from: tuple[Principal, ...], now: str,
) -> Principal:
    """Return the reviewer if this is a current PASS for exactly this action and resource."""
    if statement is None:
        raise ContractError("review_missing")
    reviewer = authority.verify(statement, kind="trust.review", role="reviewer", now=now)
    if reviewer.plane != "governance":
        raise ContractError("reviewer_outside_governance")
    if reviewer.controller in {principal.controller for principal in apart_from}:
        raise ContractError("reviewer_not_independent")
    envelope, finding = statement["record"]["envelope"], statement["record"]["payload"]
    if (finding["action"], finding["resource"]) != (action, resource):
        raise ContractError("review_mismatch")
    if envelope["decision"]["outcome"] != "PASS":
        raise ContractError("review_not_passed")
    if now >= finding["expires_at"]:
        raise ContractError("review_expired")
    if envelope["policy_epoch"] != authority.store.epoch:
        raise ContractError("stale_policy_epoch")
    return reviewer
