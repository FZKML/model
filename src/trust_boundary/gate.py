"""Default-deny gate for every crossing between planes."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Ledger, Record, loads, parse_time, seal, validate, verify

from .authority import Authority, Principal, Statement
from .labels import CLASSES
from .store import GovernanceStore

ISSUER = "capability_issuer"
HOLDER = "capability_holder"
REVIEWER = "reviewer"


@cache
def boundary_map() -> dict[str, dict[str, Any]]:
    value = loads((Path(__file__).parent / "boundary_map.json").read_bytes())
    validate(value, "trust/boundary_map-1.0.0.json")
    edges = {edge["id"]: edge for edge in value["edges"]}
    if len(edges) != len(value["edges"]):
        raise ContractError("duplicate_edge")
    return edges


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    receipt: Record


class Gate:
    def __init__(self, store: GovernanceStore, ledger: Ledger, authority: Authority) -> None:
        self.store = store
        self.ledger = ledger
        self.authority = authority

    def check(
        self, request: Any, capability: Any, *, review: Any = None, now: str
    ) -> Decision:
        """Decide one use, spend the capability if allowed, and record the outcome."""
        caller: Principal | None = None
        try:
            parse_time(now)
            caller = self.authority.verify(request, kind="trust.request", role=HOLDER, now=now)
            self._evaluate(caller, request, capability, review, now)
            reason = "capability_valid"
        except ContractError as error:
            reason = error.code
        return self._record(caller, request, capability, reason, now)

    def _evaluate(
        self, caller: Principal, request: Statement, capability: Any, review: Any, now: str
    ) -> None:
        issuer = self.authority.verify(capability, kind="trust.capability", role=ISSUER, now=now)
        if issuer.plane != "governance":
            raise ContractError("issuer_outside_governance")
        grant, wanted = capability["record"]["payload"], request["record"]["payload"]
        digest = capability["record"]["envelope"]["digest"]

        edge = boundary_map().get(grant["edge"])
        if edge is None or edge["action"] != grant["action"]:
            raise ContractError("no_such_edge")
        if wanted["capability"] != digest:
            raise ContractError("capability_mismatch")
        if caller.id != grant["holder"] or caller.plane != edge["holder"]:
            raise ContractError("holder_mismatch")
        if wanted["action"] != grant["action"]:
            raise ContractError("action_mismatch")
        if wanted["resource"] != grant["resource"]:
            raise ContractError("resource_mismatch")
        if CLASSES.index(grant["data_class"]) > CLASSES.index(edge["max_data_class"]):
            raise ContractError("data_class_exceeded")
        lifetime = parse_time(grant["expires_at"]) - parse_time(grant["not_before"])
        if not 0 < lifetime.total_seconds() <= edge["max_ttl_seconds"]:
            raise ContractError("lifetime_exceeded")
        if not grant["not_before"] <= now < grant["expires_at"]:
            raise ContractError("capability_expired")
        if edge["independent_review"]:
            self._reviewed(caller, issuer, grant, review, now)

        # State checks and the single use are one step. Stop, revoke and epoch changes
        # take the same write lock, so none can slip between the check and the use.
        with self.store.transaction():
            if self.store.stopped:
                raise ContractError("stopped")
            if self.ledger.epoch != self.store.epoch:
                raise ContractError("stale_restore")
            statements = [capability, request] + ([review] if edge["independent_review"] else [])
            if any(
                item["record"]["envelope"]["policy_epoch"] != self.store.epoch for item in statements
            ):
                raise ContractError("stale_policy_epoch")
            for item in statements:
                # Repeat verification under the lock: authority may have been revoked since.
                envelope = item["record"]["envelope"]
                self.authority.verify(
                    item, kind=envelope["kind"], role=envelope["actor"]["role"], now=now
                )
            self.store.spend(digest)

    def _reviewed(
        self, caller: Principal, issuer: Principal, grant: dict[str, Any], review: Any, now: str
    ) -> None:
        if review is None:
            raise ContractError("review_missing")
        reviewer = self.authority.verify(review, kind="trust.review", role=REVIEWER, now=now)
        if reviewer.controller in (caller.controller, issuer.controller):
            raise ContractError("reviewer_not_independent")
        finding = review["record"]["payload"]
        if (finding["action"], finding["resource"]) != (grant["action"], grant["resource"]):
            raise ContractError("review_mismatch")
        if review["record"]["envelope"]["decision"]["outcome"] != "PASS":
            raise ContractError("review_not_passed")
        if now >= finding["expires_at"]:
            raise ContractError("review_expired")

    def _record(
        self, caller: Principal | None, request: Any, capability: Any, reason: str, now: str
    ) -> Decision:
        allowed = reason == "capability_valid"

        def pin(statement: Any) -> str | None:
            # Quote digests only for an authenticated caller, and only of intact records.
            if caller is None:
                return None
            try:
                return str(verify(statement["record"])["envelope"]["digest"])
            except (ContractError, KeyError, TypeError):
                return None

        with self.ledger.transaction():
            count = self.ledger.db.execute(
                "SELECT count(*) FROM records WHERE kind = 'trust.gate_decision'"
            ).fetchone()[0]
            receipt = seal(
                kind="trust.gate_decision",
                subject_id=f"gate:decision:{count + 1}",
                payload={
                    "schema_version": "1.0.0",
                    "caller": caller.id if caller else None,
                    "request": pin(request),
                    "capability": pin(capability),
                    "allowed": allowed,
                },
                purpose="governance",
                actor={"id": "governance:gate", "role": "gate"},
                policy_epoch=self.ledger.epoch,
                created_at=now,
                outcome="ALLOW" if allowed else "DENY",
                reasons=[reason],
                invalidated_by=["capability_revoked", "input_changed", "policy_epoch_advanced"],
            )
            self.ledger.append(receipt)
        return Decision(allowed, reason, receipt)
