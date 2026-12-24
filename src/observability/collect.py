"""Receive reports at least once, count them once, and never disturb the work they describe."""

import hashlib
import hmac
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, seal

ATTEMPT, REVIEW, CONFLICT, RESERVATION, SUMMARY = (
    f"metrics.{name}" for name in ("attempt", "review", "conflict", "reservation", "summary")
)


def run_key(secret: bytes, task: str) -> str:
    """A name for a task that only the holder of ``secret`` can connect to it."""
    if len(secret) < 32:
        raise ContractError("weak_key")
    return "run:" + hmac.new(secret, task.encode(), hashlib.sha256).hexdigest()[:32]


def record(ledger: Ledger, kind: str, subject: str, payload: dict[str, Any], now: str,
           previous: Record | None = None) -> Record:
    sealed = seal(
        kind=kind, subject_id=subject, payload={"schema_version": "1.0.0", **payload}, purpose="evidence",
        actor={"id": "governance:metrics", "role": "metrics"}, policy_epoch=ledger.epoch,
        created_at=now, previous=previous,
    )
    ledger.append(sealed)
    return sealed


class Metrics:
    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger
        self.dropped = 0

    def emit(self, kind: str, payload: dict[str, Any], now: str) -> bool:
        """For running work: report without ever raising. False means that the report is lost."""
        try:
            self.receive(kind, payload, now)
        except Exception:  # Whatever went wrong here, the work and its outcome stand.
            self.dropped += 1
            return False
        return True

    def receive(self, kind: str, payload: dict[str, Any], now: str) -> bool:
        """Store one report. True if new, False if already known. A different one is a conflict."""
        if kind == ATTEMPT:
            subject = f"{payload['run']}/{payload['attempt']}"
        elif kind == REVIEW:
            subject = f"{payload['run']}/{payload['review']}"
        else:
            raise ContractError("unknown_kind")
        for cell in _cells(payload):
            if (cell["value"] is None) != (cell["basis"] == "missing"):
                raise ContractError("contradictory_cell")
        with self.ledger.transaction():
            known = self.ledger.head(kind, subject)
            if known is None:
                record(self.ledger, kind, subject, payload, now)
                return True
            if canonical(known["payload"]) == canonical({"schema_version": "1.0.0", **payload}):
                return False
            if self.ledger.head(CONFLICT, subject) is None:
                record(self.ledger, CONFLICT, subject, {"about": subject, "run": payload["run"]}, now)
        # Raised after the conflict is stored, so that it is kept.
        raise ContractError("conflicting_event")


def _cells(payload: dict[str, Any]) -> list[dict[str, Any]]:
    nested = [*payload.get("stages", {}).values(), *payload.get("usage", {}).values()]
    named = [payload[name] for name in ("inference_calls", "seconds", "cost_microunits") if name in payload]
    return [*nested, *named]
