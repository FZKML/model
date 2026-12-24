"""A synthetic local store and an in-memory stand-in for a cloud."""

from fzkml_common import Ledger, Record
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

    def add(self, text: str = "one", created: str = NOW) -> str:
        record = note(text, subject_id=f"synthetic:note:{text}", created_at=created)
        self.ledger.append(record)
        return str(record["envelope"]["digest"])

    def copied(self, *texts: str) -> list[str]:
        digests = [self.add(text) for text in texts]
        for digest in digests:
            self.sync.push(digest, "internal")
        self.sync.deliver()
        return digests

    def name(self, digest: str) -> str:
        return self.keys.name(digest)

    def new_machine(self, keys: KeyRing | None = None) -> tuple[Sync, GovernanceStore, Ledger]:
        """The same cloud, seen from a machine that has lost all its local state."""
        store, ledger = GovernanceStore(), Ledger()
        return Sync(store, ledger, keys or KeyRing(MASTER), self.cloud), store, ledger


def refusals(report: Record) -> dict[str, str]:
    return {item["record"]: item["reason"] for item in report["payload"]["refused"]}
