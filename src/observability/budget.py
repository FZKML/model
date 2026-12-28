"""Stop new work before a budget is spent. Work already running belongs to its lease (#20)."""

from fzkml_common import ContractError, Ledger, Record

from .collect import RESERVATION, record


class Budget:
    def __init__(self, records: Ledger, name: str, limit: int) -> None:
        """``records`` must be the governance store's ledger, because this can deny.

        ``limit`` comes from an approved decision. This class does not check who approved it.
        """
        if limit < 0:
            raise ContractError("schema_violation", "limit")
        self.records = records
        self.name = name
        self.limit = limit
        self._read = 0
        self._latest: dict[str, int] = {}

    def charged(self) -> int:
        """Reserved and spent. An attempt whose cost is unknown keeps its whole ceiling."""
        return self._charged(lasting=not self.records.db.in_transaction)

    def _charged(self, lasting: bool) -> int:
        """Read only what was added since the last look, or every admission would read the whole history.

        The ledger only appends, so an earlier record cannot have changed. Without ``lasting`` nothing is
        remembered, because an enclosing transaction may still take its records back.
        """
        read, latest = self._read, dict(self._latest)
        for number, body in self.records.db.execute(
            "SELECT seq, body FROM records WHERE kind = ? AND seq > ? ORDER BY seq", (RESERVATION, read)
        ).fetchall():
            item = self.records.reader.load(body)
            if item["payload"]["budget"] == self.name:
                latest[item["envelope"]["subject"]["id"]] = item["payload"]["charged"]
            read = number
        if lasting:
            self._read, self._latest = read, latest
        return sum(latest.values())

    def admit(self, run: str, attempt: int, ceiling: int, now: str) -> Record:
        """Hold the highest cost of one new attempt, or refuse it."""
        subject = self._subject(run, attempt)
        lasting = not self.records.db.in_transaction
        with self.records.transaction():
            if self.records.head(RESERVATION, subject) is not None:
                raise ContractError("already_reserved")
            charged = self._charged(lasting)
            if charged >= self.limit or charged + ceiling > self.limit:
                raise ContractError("budget_overrun")
            return record(self.records, RESERVATION, subject, {
                "budget": self.name, "run": run, "attempt": attempt, "state": "OPEN",
                "ceiling": ceiling, "charged": ceiling,
            }, now)

    def settle(self, run: str, attempt: int, cost: int | None, now: str) -> Record:
        """Replace the hold by the real cost, also when that is higher. Unknown keeps the hold."""
        subject = self._subject(run, attempt)
        with self.records.transaction():
            held = self.records.head(RESERVATION, subject)
            if held is None:
                raise ContractError("unknown_reservation")
            if held["payload"]["state"] != "OPEN":
                raise ContractError("already_settled")
            charged = held["payload"]["ceiling"] if cost is None else cost
            changed = {
                key: value for key, value in held["payload"].items() if key != "schema_version"
            }
            return record(self.records, RESERVATION, subject, {
                **changed, "state": "SETTLED", "charged": charged,
            }, now, previous=held)

    def _subject(self, run: str, attempt: int) -> str:
        return f"budget:{self.name}:{run}/{attempt}"
