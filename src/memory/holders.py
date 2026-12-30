"""Places outside the memory store that keep copies. Each must be able to forget."""

from collections.abc import Callable
from typing import Protocol

from fzkml_common import ContractError, Record
from retrieval import Corpus

from .store import Memory

Dead = Callable[[str], bool]


class Holder(Protocol):
    name: str

    def purge(self, dead: Dead) -> int:
        """Delete everything ``dead`` says is gone and return how much. Must be repeatable.

        Raise ConnectionError if the holder cannot be reached.
        """

    def residual(self, dead: Dead) -> int:
        """Look again and count what is still there."""


class CorpusHolder:
    """Search passages, and with them every cached ranking that used them."""

    def __init__(self, name: str, corpus: Corpus) -> None:
        self.name, self.corpus = name, corpus

    def _found(self, dead: Dead) -> list[str]:
        chunks = self.corpus.chunks
        gone = {item for item in {chunk.identity for chunk in chunks.values()} if dead(item)}
        return [key for key, chunk in chunks.items() if chunk.identity in gone]

    def purge(self, dead: Dead) -> int:
        found = self._found(dead)
        if found:
            self.corpus.drop(found)
        return len(found)

    def residual(self, dead: Dead) -> int:
        return len(self._found(dead))


class Worker:
    """A remote copy. It may serve a copy only while it can ask whether the item still stands."""

    def __init__(self, name: str, memory: Memory) -> None:
        self.name, self.memory = name, memory
        self.connected = True
        self.copies: dict[str, bytes] = {}

    def fetch(self, key: str, *, principal: str, decision: Record, now: str) -> None:
        with self.memory.store.transaction():
            self._reach()
            self.copies[key] = self.memory.read(key, principal=principal, decision=decision, now=now)

    def read(self, key: str, *, principal: str, decision: Record, now: str) -> bytes:
        with self.memory.store.transaction():
            if key not in self.copies:
                raise ContractError("unknown_item")
            if not self.connected:
                raise ContractError("authority_unreachable")
            with self.memory.using(key, principal=principal, decision=decision, now=now):
                return self.memory._verified_content(key, self.copies[key])

    def reconnect(self) -> int:
        """Forget first, then serve."""
        with self.memory.store.transaction():
            if self.memory.store.stopped or self.memory.store.epoch != self.memory.ledger.epoch:
                raise ContractError("authority_unreachable")
            removed = self._drop(self.memory.dead)
            self.connected = True
            return removed

    def _reach(self) -> None:
        if not self.connected:
            raise ConnectionError(self.name)

    def _drop(self, dead: Dead) -> int:
        found = [key for key in self.copies if dead(key)]
        for key in found:
            del self.copies[key]
        return len(found)

    def purge(self, dead: Dead) -> int:
        self._reach()
        return self._drop(dead)

    def residual(self, dead: Dead) -> int:
        self._reach()
        return sum(dead(key) for key in self.copies)
