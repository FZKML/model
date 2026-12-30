"""A cache with a limit on entries and on bytes. The entry unused for longest goes first."""

from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator
from typing import Generic, TypeVar

from fzkml_common import ContractError

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class Bounded(Generic[K, V]):
    """What stays depends only on the order of calls: no clock, no randomness, no garbage collector.

    Sizes are estimates that the caller gives. They are the same on every machine.
    """

    def __init__(self, entries: int, size: int) -> None:
        if entries < 0 or size < 0:
            raise ContractError("invalid_limit")
        self.entries, self.size = entries, size
        self.used = self.evicted = 0
        self._held: OrderedDict[K, tuple[V, int]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._held)

    def __iter__(self) -> Iterator[K]:
        """Oldest use first. A copy, so entries may be removed while looping."""
        return iter(list(self._held))

    def get(self, key: K) -> V | None:
        row = self._held.get(key)
        if row is None:
            return None
        self._held.move_to_end(key)
        return row[0]

    def put(self, key: K, value: V, size: int) -> bool:
        """Keep it if it can fit at all, and make room. False means it was not kept."""
        self.pop(key)
        if not self.make_room(size):
            return False
        self._held[key] = value, size
        self.used += size
        return True

    def make_room(self, size: int) -> bool:
        """Evict before constructing an entry with this estimated size."""
        if size > self.size or not self.entries:
            return False
        while self._held and (len(self._held) >= self.entries or self.used + size > self.size):
            self.pop(next(iter(self._held)))
            self.evicted += 1
        return True

    def pop(self, key: K) -> V | None:
        row = self._held.pop(key, None)
        if row is None:
            return None
        self.used -= row[1]
        return row[0]

    def discard(self, unwanted: Callable[[K], bool]) -> None:
        for key in self:
            if unwanted(key):
                self.pop(key)
