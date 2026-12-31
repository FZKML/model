"""Ask the rights engine again at every boundary. Nothing here grants anything."""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice

from fzkml_common import ContractError, Record
from policy import RightsEngine
from policy.engine import MAX_BATCH

_AUDIENCES = ("named_principals", "organization", "public")


@dataclass
class Access:
    """Decisions one principal holds. They are hints: the engine re-evaluates each one."""

    engine: RightsEngine
    principal: str
    purpose: str
    audience: str
    decisions: Iterable[Record]
    held: dict[tuple[str, str], list[Record]] = field(init=False)

    def __post_init__(self) -> None:
        if self.audience not in _AUDIENCES:
            raise ContractError("invalid_audience")
        self.decisions = tuple(self.decisions)
        self.held = {}
        for record in self.decisions:
            payload = record["payload"]
            # The engine binds purpose and audience to the request. Match them to this use.
            if not self._in_scope(record):
                continue
            for source in payload["sources"]:
                key = (payload["operation"], source["identity"])
                self.held.setdefault(key, []).append(record)

    def _in_scope(self, record: Record) -> bool:
        payload = record["payload"]
        audience = payload.get("audience")
        return (payload.get("declared_purpose") == self.purpose and self.audience in _AUDIENCES
                and audience in _AUDIENCES and _AUDIENCES.index(audience) >= _AUDIENCES.index(self.audience))

    @property
    def epoch(self) -> int:
        return self.engine.store.epoch

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        """The identities usable right now, each with the decision that allows it."""
        return self._permitted(operation, identities, now)

    def _permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        matched = {identity for identity in identities if (operation, identity) in self.held}
        remaining = {
            identity: filter(self._in_scope, self.held[operation, identity]) for identity in sorted(matched)
        }
        found = {}
        while remaining:
            pairs = ((record, identity) for identity, records in remaining.items()
                     if (record := next(records, None)) is not None)
            again = {}
            while batch := list(islice(pairs, MAX_BATCH)):
                for (record, identity), usable in zip(batch, self._batch(batch, operation, now), strict=True):
                    if usable:
                        found[identity] = record["envelope"]["digest"]
                    else:
                        again[identity] = remaining[identity]
            remaining = again
        return dict(sorted(found.items()))

    def _batch(self, batch: list[tuple[Record, str]], operation: str, now: str) -> list[bool]:
        try:
            codes = self.engine.refusals(batch, principal=self.principal, operation=operation, now=now)
        except ContractError:
            # The batch may cover too many sources or contain a fault shared by several checks.
            # Let the normal one-at-a-time path independently settle each candidate.
            return [self._holds(record, operation, identity, now) for record, identity in batch]
        return [code is None for code in codes]

    def _holds(self, record: Record, operation: str, identity: str, now: str) -> bool:
        try:
            with self.engine.using(
                record, principal=self.principal, operation=operation, identity=identity, now=now
            ):
                return True
        except ContractError:
            return False

    @contextmanager
    def hold(
        self, operations: Iterable[str], identities: Iterable[str], now: str
    ) -> Iterator[None]:
        """Keep every right in place while the body runs, or raise before it starts.

        A withdrawal waits for the body to finish. Keep the body short.
        """
        wanted = frozenset(identities)
        # Match the rights engine's lock order. Batch results are consumed only while both
        # locks are still held, and the next boundary always performs its own checks.
        with self.engine.store.transaction(), self.engine.ledger.transaction():
            for operation in dict.fromkeys(operations):
                if self._permitted(operation, wanted, now).keys() != wanted:
                    raise ContractError("context_not_permitted")
            yield
