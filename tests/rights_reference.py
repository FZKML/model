"""The permission check as it was before #164 and #165: every record scanned and verified again, nothing shared."""

from copy import copy
from typing import Any

from fzkml_common import ContractError, Ledger, Record
from policy import RightsEngine
from source_identity import Registry

OLD_FIND = (
    "SELECT body FROM records WHERE kind = ?"
    " AND json_extract(CAST(body AS TEXT), '$.payload.' || ?) = ? ORDER BY seq"
)


def scan(ledger: Ledger, kind: str, field: str, value: str) -> list[Record]:
    """The lookup before #164, word for word."""
    return [ledger.reader.load(row[0]) for row in ledger.db.execute(OLD_FIND, (kind, field, value)).fetchall()]


class _Scanning(Ledger):
    def find(self, kind: str, field: str, value: str) -> list[Record]:
        return scan(self, kind, field, value)


class _Forgetful(dict[Any, Any]):
    """Never has anything, so everything is worked out again."""

    def __contains__(self, key: object) -> bool:
        return False


class _Nothing:
    """Stands in for a snapshot and shares nothing between two reads."""

    def __init__(self, engine: RightsEngine) -> None:
        self.records = copy(engine.store.records)
        self.records.__class__ = _Scanning
        self.registry = Registry(self.records, engine.store)
        self.grants, self.current = _Forgetful(), _Forgetful()
        self.withdrawals = _Forgetful()


class Reference(RightsEngine):
    def _snapshot(self) -> Any:
        return _Nothing(self)


def reason(engine: RightsEngine, decision: Record, identity: str, **use: Any) -> str | None:
    """Why ``using`` refuses, or None."""
    try:
        with engine.using(decision, identity=identity, **use):
            return None
    except ContractError as error:
        return error.code
