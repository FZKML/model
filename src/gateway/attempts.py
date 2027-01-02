"""One durable record per inference attempt. The next state is stored before the step it allows."""

from typing import Any

from broker import Broker
from fzkml_common import ContractError, Ledger, Record, seal

ATTEMPT = "inference.attempt"
SETTLEMENT, RESERVATION = "task.settlement", "metrics.reservation"
OPERATION = "request_inference"
NOTHING = {"input_tokens": 0, "output_tokens": 0, "output_bytes": 0, "cost_microunits": 0}
_NEXT = {
    "CREATED": {"RESERVED", "CANCELLED"},
    "RESERVED": {"AUTHORIZED", "CANCELLED"},
    "AUTHORIZED": {"COUNTING", "CANCELLED"},
    "COUNTING": {"GENERATING", "CANCELLED"},
    "GENERATING": {"SETTLED", "CANCELLED", "INDETERMINATE"},
    # Only an explicit reconciliation leads on from here, and only while the usage is unknown.
    "INDETERMINATE": {"SETTLED"},
    "CANCELLED": {"SETTLED"},
    "SETTLED": set(),
}
OPEN = ("CREATED", "RESERVED", "AUTHORIZED", "COUNTING", "GENERATING")


def subject(request: str, number: int) -> str:
    return f"inference:attempt:{request.removeprefix('sha256:')}/{number}"


def run_name(request: str) -> str:
    """The name of this request in the budget (#40)."""
    return "run:" + request.removeprefix("sha256:")[:32]


class Attempts:
    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger

    def of(self, request: str) -> list[Record]:
        """The latest state of every attempt at one request, oldest first."""
        found: list[Record] = []
        while (head := self.ledger.head(ATTEMPT, subject(request, len(found) + 1))) is not None:
            found.append(head)
        return found

    def latest(self, states: tuple[str, ...] | None = None) -> list[Record]:
        """The latest state of every attempt, or of those in one of ``states``."""
        wanted = "" if states is None else (
            f" AND json_extract(CAST(body AS TEXT), '$.payload.state') IN ({', '.join('?' * len(states))})"
        )
        rows = self.ledger.db.execute(
            "SELECT body FROM records WHERE seq IN (SELECT max(seq) FROM records WHERE kind = ? GROUP BY subject)"
            + wanted + " ORDER BY seq", (ATTEMPT, *(states or ())),
        ).fetchall()
        return [self.ledger.reader.load(row[0]) for row in rows]

    def create(self, payload: dict[str, Any], now: str) -> Record:
        """Store the intention, before anything is reserved or redeemed. At most one per decision."""
        with self.ledger.transaction():
            earlier = self.of(payload["request"])
            if any(item["payload"]["decision"] == payload["decision"] for item in earlier):
                raise ContractError("capability_replayed")
            for item in earlier:
                previous = item["payload"]
                if previous["state"] in (*OPEN, "INDETERMINATE") or (
                    previous["usage"] is None and (not previous["provider_stopped"] or previous["generation"] != "none")
                ):
                    # The prior call may still be running, or may already have generated a result.
                    raise ContractError("unresolved_attempt")
                if previous["reason"] == "reply_accepted":
                    raise ContractError("already_answered")
            if len(earlier) >= 1000:
                raise ContractError("too_many_attempts")
            return self._store({
                **payload, "state": "CREATED", "reason": "created", "number": len(earlier) + 1,
                "generation": "none", "usage": None, "provider_stopped": True, "receipt": None,
                "quarantined": None, "settled_by": None, "evidence": None,
            }, now, None)

    def again(self, attempt: Record) -> Record:
        """Its latest state."""
        head = self.ledger.head(ATTEMPT, attempt["envelope"]["subject"]["id"])
        if head is None:
            raise ContractError("unknown_attempt")
        return head

    def moved(self, attempt: Record) -> bool:
        return bool(self.again(attempt)["envelope"]["digest"] != attempt["envelope"]["digest"])

    def advance(self, attempt: Record, state: str, now: str, **changes: Any) -> Record:
        """Store the next state. Refused if anybody else moved this attempt in the meantime."""
        held = attempt["payload"]
        if state not in _NEXT[held["state"]] or (held["state"] not in OPEN and held["usage"] is not None):
            raise ContractError("attempt_state")
        payload = {key: value for key, value in held.items() if key != "schema_version"}
        try:
            return self._store({**payload, "reason": state.lower(), **changes, "state": state}, now, attempt)
        except ContractError as error:
            if error.code in ("stale_revision", "broken_lineage"):
                raise ContractError("attempt_superseded") from None
            raise

    def _store(self, payload: dict[str, Any], now: str, previous: Record | None) -> Record:
        known = payload["usage"] is not None
        record = seal(
            kind=ATTEMPT, subject_id=subject(payload["request"], payload["number"]),
            payload={"schema_version": "1.0.0", **payload}, purpose="evidence",
            actor={"id": "execution:gateway", "role": "gateway"}, policy_epoch=self.ledger.epoch,
            created_at=now, previous=previous, reasons=[payload["reason"]],
            outcome="NOT_APPLICABLE" if known or payload["state"] in OPEN else "NO_DECISION",
            invalidated_by=["attempt_advanced"],
        )
        if not self.ledger.append(record):
            # Somebody else stored exactly this step in the same second. Only one of us may go on.
            raise ContractError("attempt_superseded")
        return record


class Books:
    """Bring the broker (#20) and the budget (#40) in line with an attempt that has ended."""

    def __init__(self, broker: Broker, budget: Any) -> None:
        self.broker = broker
        self.budget = budget

    def redeemed(self, decision: str) -> bool:
        """Whether a tracked executor ever got this decision, whatever became of it."""
        return self.broker.unsettled(decision) or self.settlement(decision) is not None

    def settlement(self, decision: str) -> Record | None:
        return self.broker.store.records.head(SETTLEMENT, "task:settlement:" + decision.removeprefix("sha256:"))

    def hold(self, attempt: Record) -> Record | None:
        item = attempt["payload"]
        if item["budget"] is None:
            return None
        name = f"budget:{item['budget']}:{run_name(item['request'])}/{item['number']}"
        return self.broker.store.records.head(RESERVATION, name)

    def check_charge(self, attempt: Record, cost: int | None) -> Record | None:
        """Check the durable hold and any prior charge against this attempt."""
        item = attempt["payload"]
        held = self.hold(attempt)
        if held is None:
            if item["budget"] is not None and self.redeemed(item["decision"]):
                raise ContractError("unknown_reservation")
            return None
        entry = held["payload"]
        ceiling = item["reserved"]["cost_microunits"]
        if entry["ceiling"] != ceiling or (
            entry["state"] == "OPEN" and entry["charged"] != ceiling
        ) or (
            entry["state"] != "OPEN" and cost is not None and entry["charged"] != cost
        ):
            raise ContractError("conflicting_settlement")
        return held

    def close(self, attempt: Record, now: str, stopped: bool = False) -> None:
        """Safe to repeat. What was not measured is reported as unknown, and its hold stays.

        ``stopped`` says that a call which had been given up on has ended since.
        """
        item = attempt["payload"]
        if item["state"] in OPEN:
            raise ContractError("attempt_state")
        usage, decision = item["usage"], item["decision"]
        cost = None if usage is None else usage["cost_microunits"]
        held = self.check_charge(attempt, cost)
        charge = cost is not None and held is not None and held["payload"]["state"] == "OPEN"
        if charge and (self.budget is None or self.budget.name != item["budget"]):
            raise ContractError("budget_unavailable")
        if (item["provider_stopped"] or stopped) and self.broker.unsettled(decision):
            outcome = {"SETTLED": "failed", "CANCELLED": "cancelled", "INDETERMINATE": "interrupted"}[item["state"]]
            if item["reason"] == "reply_accepted":
                outcome = "completed"
            self.broker.settle(decision, outcome=outcome, now=now, used=None if usage is None else {
                "actions": 1, "cpu_seconds": 0, "tokens": usage["input_tokens"] + usage["output_tokens"],
                "output_bytes": usage["output_bytes"], "cost_microunits": usage["cost_microunits"],
            })
        if charge:
            self.budget.settle(run_name(item["request"]), item["number"], cost, now)


__all__ = ["ATTEMPT", "NOTHING", "OPEN", "OPERATION", "Attempts", "Books", "run_name", "subject"]
