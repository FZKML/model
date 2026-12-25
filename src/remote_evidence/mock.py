"""Stand-ins with the guarantees, and the lack of them, that the design relies on."""

import hashlib
import hmac
from dataclasses import dataclass, field

from fzkml_common import ContractError, canonical, sha256

MAX_OBJECT_BYTES = 2 << 20


class Bucket:
    """Creates a name once. A locked object cannot be deleted before its lock ends."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.locked: set[str] = set()

    def create(self, name: str, data: bytes) -> bool:
        if name in self.objects:
            return False
        self.objects[name] = data
        return True

    def delete(self, name: str) -> bool:
        if name in self.locked:
            return False
        self.objects.pop(name, None)
        return True


class Index:
    """A table with a unique name. It can lag behind or be restored to an older state."""

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}

    def insert(self, name: str, sealed_digest: str) -> None:
        if self.rows.setdefault(name, sealed_digest) != sealed_digest:
            raise ContractError("index_conflict")


@dataclass
class Message:
    name: str
    attempts: int = 0


class Queue:
    """At least once: anything not acknowledged comes again, and so may anything that was."""

    def __init__(self, max_attempts: int = 4) -> None:
        self.max_attempts = max_attempts
        self.waiting: list[Message] = []
        self.dead: list[str] = []

    def send(self, name: str) -> None:
        self.waiting.append(Message(name))

    def receive(self) -> list[Message]:
        batch, self.waiting = self.waiting, []
        return batch

    def retry(self, message: Message) -> None:
        message.attempts += 1
        if message.attempts >= self.max_attempts:
            self.dead.append(message.name)
        else:
            self.waiting.append(message)


class Ingest:
    """The only way to write. It can store sealed bytes and can neither read nor delete them."""

    def __init__(self, bucket: Bucket, index: Index, secret: bytes) -> None:
        self.bucket = bucket
        self.index = index
        self._secret = secret

    @staticmethod
    def sign(secret: bytes, name: str, data: bytes) -> str:
        request = canonical({"name": name, "digest": sha256(data), "size": len(data)})
        return hmac.new(secret, request, hashlib.sha256).hexdigest()

    def put(self, name: str, data: bytes, signature: str) -> None:
        if not 0 < len(data) <= MAX_OBJECT_BYTES:
            raise ContractError("object_too_large")
        if not hmac.compare_digest(signature, self.sign(self._secret, name, data)):
            raise ContractError("unauthenticated")
        if not self.bucket.create(name, data) and self.bucket.objects[name] != data:
            raise ContractError("object_conflict")
        # Object first. A crash here leaves an object without a row, which the next delivery repairs.
        self.index.insert(name, sha256(data))


@dataclass
class Cloud:
    secret: bytes
    boundary: str = "mock"
    bucket: Bucket = field(default_factory=Bucket)
    index: Index = field(default_factory=Index)
    queue: Queue = field(default_factory=Queue)

    def __post_init__(self) -> None:
        self.ingest = Ingest(self.bucket, self.index, self.secret)
