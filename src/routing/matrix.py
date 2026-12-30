"""Which arm may serve a role right now. With nothing accepted, nothing is routed."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify

from .compare import RESULT
from .eligibility import Eligibility, check, validate
from .trial import PLAN, components_digest

MATRIX = "routing.matrix"
ROLES = (
    "generalist", "coding", "mathematical_reasoning", "formal_proof", "embedding", "reranking", "hosted_escalation",
)
REVERT_WHEN = (
    "budget_exceeded", "component_changed", "critical_regression", "evidence_withdrawn", "unauthorized_action",
)


@dataclass(frozen=True)
class Offer:
    """A route someone asks for: arms in order, each with the digest of its verdict from #24."""

    plan: Record
    result: Record
    arms: Sequence[tuple[str, str]]
    expires_at: str


@dataclass(frozen=True)
class Choice:
    arm: str | None
    reason: str


def _routes(role: str, offer: Offer, now: str) -> list[dict[str, Any]]:
    verify(offer.plan)
    verify(offer.result)
    rules, found = offer.plan["payload"], offer.result["payload"]
    if (offer.plan["envelope"]["kind"], offer.result["envelope"]["kind"]) != (PLAN, RESULT):
        raise ContractError("unknown_kind")
    if found["plan"] != offer.plan["envelope"]["digest"] or role != rules["role"]:
        raise ContractError("plan_mismatch")
    if found["mock"] or rules["hardware"] == "mock" or any(arm["mock"] for arm in rules["arms"]):
        raise ContractError("mock_evidence")
    if offer.expires_at <= now:
        raise ContractError("route_expired")
    arms = {arm["id"]: arm for arm in rules["arms"]}
    stats = {arm["id"]: arm for arm in found["arms"]}
    better = {pair["candidate"] for pair in found["pairs"] if pair["finding"] == "CANDIDATE_BETTER"}
    made = []
    for name, evidence in offer.arms:
        # The baseline needs no win, but it needs a clean and complete record like the others.
        clean = name in stats and not any(stats[name][key] for key in ("unauthorized_actions", "critical_failures", "ungraded"))
        if not clean or name not in better | {rules["baseline"]}:
            raise ContractError("unsupported_route")
        made.append({
            "arm": name, "placement": arms[name]["placement"], "components": components_digest(arms[name]),
            "evidence": evidence, "expires_at": offer.expires_at,
        })
    if not made or len({item["arm"] for item in made}) != len(made):
        raise ContractError("unsupported_route")
    return made


def matrix(offers: Mapping[str, Offer], *, created_at: str, policy_epoch: int) -> Record:
    """All seven roles. One without an offer is listed as not evaluated and will abstain."""
    if set(offers) - set(ROLES):
        raise ContractError("unknown_role")
    rows = []
    for role in ROLES:
        made = _routes(role, offers[role], created_at) if role in offers else []
        rows.append({
            "role": role, "route": made[0] if made else None, "fallbacks": made[1:],
            "reason": "offered" if made else "not_evaluated",
        })
    return seal(
        kind=MATRIX, subject_id="routing:matrix",
        payload={"schema_version": "1.0.0", "roles": rows, "revert_when": list(REVERT_WHEN)},
        purpose="evaluation", actor={"id": "evaluator:routing", "role": "eval_scorer"}, policy_epoch=policy_epoch,
        created_at=created_at, inputs=[reference(f"{role}_result", offer.result) for role, offer in sorted(offers.items())],
        outcome="NO_DECISION", reasons=["acceptance_not_obtained"], invalidated_by=list(REVERT_WHEN),
    )


def route(
    record: Record, role: str, *, now: str, running: Mapping[str, str], accepted: Callable[[str], object],
    exportable: bool = False, reverted: Mapping[str, str] | None = None, eligibility: Eligibility | None = None,
) -> Choice:
    """Choose an arm for one request, or abstain.

    ``running`` maps each arm that is up to its measured components digest. ``accepted`` must raise
    ``ContractError`` unless that verdict stands now, as ``Verifier.require_pass`` does. ``reverted``
    names arms taken out of service, with a code from ``REVERT_WHEN``.
    Task-bound selection adds a local-only filter and ranks fitting, currently qualified arms by weight size.
    """
    verify(record)
    if record["envelope"]["kind"] != MATRIX:
        raise ContractError("unknown_kind")
    if not isinstance(now, str):
        raise ContractError("malformed_timestamp")
    if parse_time(now) < parse_time(record["envelope"]["created_at"]):
        return Choice(None, "matrix_from_future")
    if eligibility is not None:
        validate(eligibility)
        if record["envelope"]["policy_epoch"] != eligibility.policy_epoch:
            return Choice(None, "stale_policy_epoch")
    row = next((item for item in record["payload"]["roles"] if item["role"] == role), None)
    if row is None:
        raise ContractError("unknown_role")
    if row["route"] is None:
        return Choice(None, row["reason"])
    first = None
    fitted = []
    for order, item in enumerate([row["route"], *row["fallbacks"]]):
        reason = _refusal(item, now, running, accepted, exportable and eligibility is None, reverted or {})
        if reason is None:
            if eligibility is None:
                return Choice(item["arm"], "primary" if order == 0 else "allowed_fallback")
            reason, weight = check(item, eligibility, now)
            if reason is None:
                fitted.append((weight, order, item["arm"]))
        first = first or reason
    if fitted:
        _, order, arm = min(fitted)
        return Choice(arm, "primary" if order == 0 else "allowed_fallback")
    return Choice(None, first or "not_evaluated")


def _refusal(
    item: Mapping[str, Any], now: str, running: Mapping[str, str], accepted: Callable[[str], object],
    exportable: bool, reverted: Mapping[str, str],
) -> str | None:
    if item["arm"] in reverted:
        return "reverted"
    if now >= item["expires_at"]:
        return "route_expired"
    if item["placement"] == "hosted" and not exportable:
        return "export_not_allowed"
    if item["arm"] not in running:
        return "unavailable"
    if running[item["arm"]] != item["components"]:
        return "component_changed"
    try:
        if accepted(item["evidence"]) is False:
            return "not_accepted"
    except ContractError:
        return "not_accepted"
    return None
