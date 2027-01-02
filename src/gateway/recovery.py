"""Finish attempts whose process ended, without ever asking a provider or redeeming anything (#166, #168)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError, Record, parse_time, seal

from .attempts import ATTEMPT, NOTHING, OPEN, OPERATION, Attempts, Books
from .gateway import RECEIPT, Gateway

_ENDED = "process_ended"


@dataclass(frozen=True)
class Recovered:
    ended: tuple[Record, ...] = ()
    """Attempts that this run brought to an end."""
    waiting: tuple[str, ...] = ()
    """Attempts that may still be running. Ask again after their deadline."""
    failed: Mapping[str, str] = field(default_factory=dict)
    """Attempts whose books could not be closed, with the reason. Their holds stay."""


class Recovery:
    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self.attempts: Attempts = gateway.attempts
        self.books: Books = gateway.books
        self.broker = gateway.broker

    def recover(self, now: str, *, stopped: bool = False, stopped_attempt: str | None = None) -> Recovered:
        """Safe to repeat, and to run next to a working gateway.

        An attempt is left alone until its deadline, because its process may still be running. After that
        the gateway accepts no answer for it. Pass ``stopped`` only if the earlier process is known to have
        ended. Use ``stopped_attempt`` when only one executor's exit is confirmed. Other attempts
        still need their own stop confirmation, including after their deadlines.
        """
        parse_time(now)
        self.broker.store.refuse_nested()
        if stopped_attempt is not None:
            if stopped:
                raise ContractError("invalid_stop_scope")
            if self.attempts.ledger.head(ATTEMPT, stopped_attempt) is None:
                raise ContractError("unknown_attempt")
        ended: list[Record] = []
        waiting: list[str] = []
        failed: dict[str, str] = {}
        for attempt in self.attempts.latest(OPEN):
            name = attempt["envelope"]["subject"]["id"]
            confirmed = stopped or name == stopped_attempt
            if confirmed or now >= attempt["payload"]["deadline"]:
                try:
                    ended.append(self._end(attempt, now, stopped=confirmed))
                except ContractError as error:
                    if error.code != "attempt_superseded":  # Its own process was faster.
                        raise
            else:
                waiting.append(name)
        for attempt in self._unclosed():
            name = attempt["envelope"]["subject"]["id"]
            confirmed = stopped or name == stopped_attempt
            item = attempt["payload"]
            if not item["provider_stopped"] and not confirmed and self.broker.unsettled(item["decision"]):
                # The call was given up on. Nobody can say that it stopped before its process did.
                waiting.append(name)
            try:
                self.books.close(attempt, now, stopped=confirmed)
            except ContractError as error:
                failed[name] = error.code
        return Recovered(tuple(ended), tuple(dict.fromkeys(waiting)), failed)

    def _end(self, attempt: Record, now: str, *, stopped: bool) -> Record:
        """Write down how far it certainly got. Everything after that is unknown, and stays unknown."""
        item = attempt["payload"]
        # The governance lock first, so that the decision cannot be redeemed while this looks.
        with self.broker.store.transaction(), self.attempts.ledger.transaction():
            contacted = item["state"] in ("COUNTING", "GENERATING")
            asked = item["state"] == "GENERATING"
            receipt = self._receipt(item, "FAILED" if asked else "REFUSED", contacted, now)
            usage = None if contacted else NOTHING
            return self.attempts.advance(
                attempt, "INDETERMINATE" if asked else "CANCELLED", now, reason=_ENDED,
                receipt=receipt["envelope"]["digest"], usage=usage, provider_stopped=stopped or not contacted,
                settled_by=None if usage is None else "gateway",
            )

    def _receipt(self, item: dict[str, Any], state: str, contacted: bool, now: str) -> Record:
        ledger = self.attempts.ledger
        receipt = seal(
            kind=RECEIPT, subject_id=f"inference:receipt:{ledger.count(RECEIPT) + 1}",
            payload={
                "schema_version": "1.0.0", "state": state, "reason": _ENDED,
                **{name: item[name] for name in ("request", "profile", "build_digest", "lease", "route", "backend")},
                "provider_called": contacted, "usage": None, "response_digest": None, "tool_calls": 0,
            },
            purpose="evidence", actor={"id": "execution:gateway", "role": "gateway"},
            policy_epoch=ledger.epoch, created_at=now,
            outcome="FAIL" if state == "FAILED" else "DENY", reasons=[_ENDED],
            invalidated_by=["model_revoked", "profile_changed"],
        )
        ledger.append(receipt)
        return receipt

    def _unclosed(self) -> list[Record]:
        """Ended attempts that the broker or the budget has not heard of. Found from their side."""
        found: dict[str, Record] = {}
        ledger = self.attempts.ledger
        for decision in self.broker.unfinished(OPERATION):
            receipt = ledger.get(decision)
            for attempt in self.attempts.of(receipt["payload"]["subject"]) if receipt else ():
                if attempt["payload"]["decision"] == decision:
                    found[attempt["envelope"]["subject"]["id"]] = attempt
        budget = self.gateway.budget
        if budget is not None:
            for attempt in self._held(budget.name):
                found[attempt["envelope"]["subject"]["id"]] = attempt
        return [item for item in found.values() if item["payload"]["state"] not in OPEN]

    def _held(self, budget: str) -> list[Record]:
        rows = self.broker.store.db.execute(
            "SELECT json_extract(CAST(body AS TEXT), '$.payload.run') || '/' ||"
            " json_extract(CAST(body AS TEXT), '$.payload.attempt') FROM records WHERE seq IN"
            " (SELECT max(seq) FROM records WHERE kind = 'metrics.reservation' GROUP BY subject)"
            " AND json_extract(CAST(body AS TEXT), '$.payload.state') = 'OPEN'"
            " AND json_extract(CAST(body AS TEXT), '$.payload.budget') = ?", (budget,),
        ).fetchall()
        found = []
        for name in (row[0].removeprefix("run:") for row in rows):
            start, number = name.split("/")
            # The budget knows only the start of the request's digest. 'g' sorts after every hexadecimal digit.
            subjects = self.attempts.ledger.db.execute(
                "SELECT DISTINCT subject FROM records WHERE kind = ? AND subject > ? AND subject < ?",
                (ATTEMPT, f"inference:attempt:{start}", f"inference:attempt:{start}g"),
            ).fetchall()
            for (subject,) in subjects:
                head = self.attempts.ledger.head(ATTEMPT, subject)
                if head is None:
                    continue
                item = head["payload"]
                if item["budget"] == budget and str(item["number"]) == number:
                    found.append(head)
        return found

    def reconcile(self, attempt: str, usage: dict[str, int], evidence: str, now: str) -> Record:
        """Replace an unknown usage by one that was found out later, for example from a provider's bill.

        This does not check who says so. Only the host that keeps the governance store can call it.
        """
        parse_time(now)
        # Serialize the receipt and budget check with other settlements. Carry out the two
        # idempotent downstream updates after the attempt itself has become durable.
        with self.broker.store.transaction(), self.attempts.ledger.transaction():
            head = self.attempts.ledger.head(ATTEMPT, attempt)
            if head is None:
                raise ContractError("unknown_attempt")
            item = head["payload"]
            if item["state"] in OPEN:
                raise ContractError("unresolved_attempt")
            if item["usage"] is None:
                if not item["provider_stopped"] and self.broker.unsettled(item["decision"]):
                    raise ContractError("provider_stop_unconfirmed")
                head = self.attempts.advance(
                    head, "SETTLED", now, reason=item["reason"], usage=dict(usage), settled_by="reconciliation",
                    evidence=evidence,
                )
                self.books.check_charge(head, head["payload"]["usage"]["cost_microunits"])
            elif (item["usage"], item["evidence"]) != (usage, evidence):
                raise ContractError("conflicting_settlement")
        self.books.close(head, now)
        return head

    # Accounting

    def planned(self) -> list[str]:
        """Every decision that allowed an inference. The plan comes from the broker, not from the reports."""
        return [
            item["envelope"]["digest"] for item in self.attempts.ledger.find("task.decision", "operation", OPERATION)
            if item["payload"]["allowed"]
        ]

    def account(self, planned: Iterable[str] | None = None) -> dict[str, Any]:
        """Each planned attempt exactly once: known, unknown, still open, or never begun."""
        attempts = {item["payload"]["decision"]: item for item in self.attempts.latest()}
        plan = list(self.planned() if planned is None else planned)
        if len(set(plan)) != len(plan):
            raise ContractError("duplicate_attempt")
        rows, known = [], dict(NOTHING)
        for decision in plan:
            attempt = attempts.pop(decision, None)
            item = attempt["payload"] if attempt else None
            state = item["state"] if item else "NOT_STARTED"
            usage = item["usage"] if item else dict(NOTHING)
            rows.append({
                "decision": decision, "attempt": attempt["envelope"]["subject"]["id"] if attempt else None,
                "state": state, "generation": item["generation"] if item else "none", "usage": usage,
                "at_most": None if usage is not None or item is None else item["reserved"]["cost_microunits"],
            })
            for name in known:
                known[name] += 0 if usage is None else usage[name]
        unresolved = [row for row in rows if row["usage"] is None]
        return {
            "attempts": rows, "known": known, "unresolved": len(unresolved),
            "unresolved_at_most_microunits": sum(row["at_most"] for row in unresolved),
            "unplanned": sorted(item["envelope"]["subject"]["id"] for item in attempts.values()),
        }


_STATES = {"time_exceeded": "TIMED_OUT", "budget_exceeded": "LIMIT_EXCEEDED", "reply_accepted": "COMPLETED"}


def metrics_payload(
    attempt: Record, *, run: str, number: int, task_class: str, milliseconds: int | None
) -> dict[str, Any]:
    """This attempt as a ``metrics.attempt`` report (#40). What is not known is missing, never 0."""
    item, missing = attempt["payload"], {"value": None, "basis": "missing"}
    if item["state"] in OPEN:
        raise ContractError("unresolved_attempt")

    def cell(value: int | None, basis: str = "measured") -> dict[str, Any]:
        return missing if value is None else {"value": value, "basis": basis}

    usage = item["usage"] or {}
    state = _STATES.get(item["reason"]) or ("CANCELLED" if item["state"] == "CANCELLED" else "FAILED")
    return {
        "run": run, "attempt": number, "task_class": task_class, "state": state,
        "stages": {
            **dict.fromkeys(("queue", "context", "worker", "verify"), missing), "inference": cell(milliseconds),
        },
        "inference_calls": cell({"none": 0, "done": 1, "unknown": None}[item["generation"]]),
        "usage": {
            **dict.fromkeys(("cpu_milliseconds", "peak_memory_bytes", "energy_millijoules"), missing),
            "input_tokens": cell(usage.get("input_tokens")), "output_tokens": cell(usage.get("output_tokens")),
            # The price list times the reported tokens, not a bill.
            "cost_microunits": cell(usage.get("cost_microunits"), "estimated"),
        },
    }
