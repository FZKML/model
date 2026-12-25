"""Ask the rights engine again at every boundary. Nothing here grants anything."""

from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field

from fzkml_common import ContractError, Record
from policy import RightsEngine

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
        self.held = {}
        for record in self.decisions:
            payload = record["payload"]
            # The engine binds purpose and audience to the request. Match them to this use.
            if payload["declared_purpose"] != self.purpose or (
                _AUDIENCES.index(payload["audience"]) < _AUDIENCES.index(self.audience)
            ):
                continue
            for source in payload["sources"]:
                key = (payload["operation"], source["identity"])
                self.held.setdefault(key, []).append(record)

    @property
    def epoch(self) -> int:
        return self.engine.store.epoch

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        """The identities usable right now, each with the decision that allows it."""
        checked: dict[str, bool] = {}
        found = {}
        for identity in sorted(set(identities)):
            for record in self.held.get((operation, identity), []):
                digest = record["envelope"]["digest"]
                if digest not in checked:
                    checked[digest] = self._holds(record, operation, identity, now)
                if checked[digest]:
                    found[identity] = digest
                    break
        return found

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
        wanted = sorted(set(identities))
        with self.engine.store.transaction(), ExitStack() as stack:
            for operation in operations:
                allowed = self.permitted(operation, wanted, now)
                if set(allowed) != set(wanted):
                    raise ContractError("context_not_permitted")
                records = {
                    record["envelope"]["digest"]: (record, identity)
                    for identity in wanted
                    for record in self.held[operation, identity]
                }
                for digest in sorted(set(allowed.values())):
                    record, identity = records[digest]
                    stack.enter_context(
                        self.engine.using(
                            record,
                            principal=self.principal,
                            operation=operation,
                            identity=identity,
                            now=now,
                        )
                    )
            yield
