"""What one permission check reads. No decision is kept, and nothing is read outside the lock."""

from collections import OrderedDict
from copy import copy

from fzkml_common import ContractError, Record
from fzkml_common.envelope import Reader
from source_identity import Registry
from trust_boundary import GovernanceStore

MAX_VERIFIED = 4096
MAX_VERIFIED_BYTES = 8 * 1024 * 1024


class VerifiedReader(Reader):
    """Remembers which exact bytes passed verification. Bounded, oldest use out first.

    The ledger is still queried every time. A record that changed has other bytes, so it is
    verified again. Failures are not remembered. Callers must not change what they get.
    """

    def __init__(self, reader: Reader) -> None:
        super().__init__(reader.versions, reader.root)
        self.inner = reader
        self.seen: OrderedDict[bytes, Record] = OrderedDict()
        self.size = 0
        self.hits = self.misses = 0

    def load(self, data: bytes) -> Record:
        record = self.seen.get(data)
        if record is not None:
            self.hits += 1
            self.seen.move_to_end(data)
            return record
        self.misses += 1
        record = self.inner.load(data)
        self.seen[data] = record
        self.size += len(data)
        while len(self.seen) > MAX_VERIFIED or self.size > MAX_VERIFIED_BYTES:
            self.size -= len(self.seen.popitem(last=False)[0])
        return record


class _Registry(Registry):
    """Settles each identity once per snapshot, known or refused."""

    settled: dict[str, Record | ContractError]

    def _unconflicted(self, identity: str) -> Record:
        if identity not in self.settled:
            try:
                self.settled[identity] = super()._unconflicted(identity)
            except ContractError as error:
                self.settled[identity] = error
        found = self.settled[identity]
        if isinstance(found, ContractError):
            raise ContractError(found.code)
        return found


class Snapshot:
    """Make one after taking the lock and drop it before releasing the lock.

    While the lock is held nobody else can write, and an evaluation writes nothing.
    """

    def __init__(self, store: GovernanceStore, reader: VerifiedReader) -> None:
        self.records = copy(store.records)
        self.records.reader = reader
        self.registry = _Registry(self.records, store)
        self.registry.settled = {}
        # Source and ancestor tombstones for this transaction only.
        self.withdrawals: dict[str, bool] = {}
        # By object, principal, operation, purpose and audience: latest grants, then those that restrict.
        self.grants: dict[tuple[str, ...], tuple[list[Record], list[Record]]] = {}
        # By decision: the grants it would rest on now, or why there are none.
        self.current: dict[str, list[str] | ContractError] = {}
