"""A synthetic local store and an in-memory stand-in for a cloud."""

from fzkml_common import Ledger, reference
from remote_evidence import Cloud, KeyRing, Sync
from support import NOW, note
from trust_boundary import GovernanceStore

MASTER = b"synthetic-master".ljust(32, b"-")
WRITER = b"synthetic-writer".ljust(32, b"-")


class RemoteWorld:
    def __init__(self, cloud: bool = True) -> None:
        self.store = GovernanceStore()
        self.ledger = Ledger()
        self.keys = KeyRing(MASTER)
        self.cloud = Cloud(WRITER)
        self.sync = Sync(self.store, self.ledger, self.keys, self.cloud if cloud else None)

    def close(self) -> None:
        self.store.close()
        self.ledger.close()

    def add(self, text: str = "one", created: str = NOW, inputs: list[dict[str, str]] | None = None) -> str:
        record = note(text, subject_id=f"synthetic:note:{text}", created_at=created, inputs=inputs or [])
        self.ledger.append(record)
        return str(record["envelope"]["digest"])

    def copied(self, *texts: str) -> list[str]:
        digests = [self.add(text) for text in texts]
        for digest in digests:
            self.sync.push(digest, "internal")
        self.sync.deliver()
        return digests

    def chain(self, *texts: str, source: str | None = None) -> list[str]:
        """Each record made from the one before it, all copied. The first may come from a source."""
        inputs, made = [], []
        if source:
            inputs = [{"role": "source", "id": source, "revision": "1", "digest": "sha256:" + "e" * 64}]
        for text in texts:
            made.append(self.add(text, inputs=inputs))
            record = self.ledger.get(made[-1])
            assert record is not None
            inputs = [reference("note", record)]
            self.sync.push(made[-1], "internal")
        self.sync.deliver()
        return made

    def name(self, digest: str) -> str:
        return self.keys.name(digest)

    def new_machine(self, keys: KeyRing | None = None) -> tuple[Sync, GovernanceStore, Ledger]:
        """The same cloud, seen from a machine that has lost all its local state."""
        store, ledger = GovernanceStore(), Ledger()
        return Sync(store, ledger, keys or KeyRing(MASTER), self.cloud), store, ledger

