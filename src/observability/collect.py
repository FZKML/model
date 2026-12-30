"""Receive reports at least once, count them once, and never disturb the work they describe."""

import hashlib
import hmac
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, seal, validate

ATTEMPT, REVIEW, CONFLICT, RESERVATION, SUMMARY = (
    f"metrics.{name}" for name in ("attempt", "review", "conflict", "reservation", "summary")
)
DISPOSITIONS = {
    "successful": "COMPLETED", "refused": "FAILED", "failed": "FAILED", "cancelled": "CANCELLED",
    "expired": "TIMED_OUT", "late": "TIMED_OUT", "limited": "LIMIT_EXCEEDED",
}


def run_key(secret: bytes, task: str) -> str:
    """A name for a task that only the holder of ``secret`` can connect to it."""
    if len(secret) < 32:
        raise ContractError("weak_key")
    return "run:" + hmac.new(secret, task.encode(), hashlib.sha256).hexdigest()[:32]


def versioned(payload: dict[str, Any]) -> dict[str, Any]:
    """Detailed terminal outcomes use v1.2. Older reports replay unchanged."""
    version = "1.2.0" if {"disposition", "dispositions"} & payload.keys() else "1.1.0" if "serving" in payload else "1.0.0"
    return {"schema_version": version, **payload}


def record(ledger: Ledger, kind: str, subject: str, payload: dict[str, Any], now: str,
           previous: Record | None = None) -> Record:
    sealed = seal(
        kind=kind, subject_id=subject, payload=versioned(payload), purpose="evidence",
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
        if kind not in (ATTEMPT, REVIEW):
            raise ContractError("unknown_kind")
        if not isinstance(payload, dict):
            raise ContractError("schema_violation")
        stated = versioned(payload)
        if kind == REVIEW and {"serving", "disposition", "dispositions"} & payload.keys():
            raise ContractError("unknown_field")
        disposition = payload.get("disposition")
        if isinstance(disposition, str) and disposition in DISPOSITIONS and DISPOSITIONS[disposition] != payload.get("state"):
            raise ContractError("contradictory_disposition")
        validate(stated, f"{kind.replace('.', '/')}-{stated['schema_version']}.json")
        subject = f"{payload['run']}/{payload['attempt' if kind == ATTEMPT else 'review']}"
        for cell in _cells(payload):
            if (cell["value"] is None) != (cell["basis"] == "missing"):
                raise ContractError("contradictory_cell")
        serving = payload.get("serving")
        if serving and serving["start"] == "warm" and serving["load_milliseconds"]["value"]:
            raise ContractError("contradictory_cell")  # Loading a model is what makes a start cold.
        with self.ledger.transaction():
            known = self.ledger.head(kind, subject)
            if known is None:
                record(self.ledger, kind, subject, payload, now)
                return True
            if canonical(known["payload"]) == canonical(stated):
                return False
            if self.ledger.head(CONFLICT, subject) is None:
                record(self.ledger, CONFLICT, subject, {"about": subject, "run": payload["run"]}, now)
        # Raised after the conflict is stored, so that it is kept.
        raise ContractError("conflicting_event")


def _cells(payload: dict[str, Any]) -> list[dict[str, Any]]:
    nested = [*payload.get("stages", {}).values(), *payload.get("usage", {}).values()]
    named = [payload[name] for name in ("inference_calls", "seconds", "cost_microunits") if name in payload]
    served = [item for item in payload.get("serving", {}).values() if isinstance(item, dict)]
    return [*nested, *named, *served]
