"""Append-only journal of receipts. What an attempt did never changes afterwards."""

from fzkml_common import ContractError, Ledger, Record

_FIXED = ("repository", "workflow", "run", "commit", "tree", "jobs")


def _facts(record: Record) -> dict[str, object]:
    facts = {key: record["payload"][key] for key in _FIXED}
    run = dict(record["payload"]["run"])
    # A later attempt moves this counter and the timestamp; the attempt itself stays the same.
    del run["latest_attempt"], run["updated_at"]
    facts["run"] = run
    return facts


def _changed(stored: Record, again: Record) -> bool:
    if _facts(stored) != _facts(again):
        return True
    # GitHub lists artifacts per run, so a retry may add some and expiry may remove some.
    now = {item["id"]: item for item in again["payload"]["artifacts"]}
    return any(
        item[key] != now[item["id"]][key]
        for item in stored["payload"]["artifacts"] if item["id"] in now
        for key in ("name", "digest", "bytes")
    )


class Journal:
    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger

    def record(self, receipts: list[Record]) -> int:
        """Store whole receipts only. Returns how many are new."""
        new = 0
        with self.ledger.transaction():
            for receipt in receipts:
                self.ledger.reader.verify(receipt)
                envelope, payload = receipt["envelope"], receipt["payload"]
                if envelope["kind"] != "ci_receipt.receipt":
                    raise ContractError("unknown_kind")
                if payload["collection"]["state"] != "COMPLETE":
                    raise ContractError("incomplete_receipt")
                head = self.ledger.head(envelope["kind"], envelope["subject"]["id"])
                if head is not None and _changed(head, receipt):
                    raise ContractError("immutable_attempt")
                self._history(receipt)
                # Collected again after a retry: the stored receipt of this attempt stays the record.
                if head is None:
                    new += self.ledger.append(receipt)
        return new

    def _history(self, receipt: Record) -> None:
        """Every earlier attempt is stored, and ended as this receipt says."""
        subject = receipt["envelope"]["subject"]["id"].rsplit(":", 1)[0]
        for item in receipt["payload"]["earlier_attempts"]:
            stored = self.ledger.head("ci_receipt.receipt", f"{subject}:{item['attempt']}")
            if stored is None:
                raise ContractError("earlier_attempt_missing")
            if stored["payload"]["run"]["conclusion"] != item["conclusion"]:
                raise ContractError("immutable_attempt")

    def attempts(self, run_id: int) -> list[Record]:
        """Every stored attempt of a run, failed ones included, in attempt order."""
        found = [
            record for record in self.ledger.history("ci_receipt.receipt")
            if record["payload"]["run"]["id"] == run_id
        ]
        return sorted(found, key=lambda item: (
            item["payload"]["run"]["attempt"], item["envelope"]["revision"]))
