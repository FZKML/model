"""Keys for the simulation. **Not real encryption.**

The construction below only behaves like authenticated encryption: a wrong key or a changed byte is
noticed. It is not reviewed and must never protect real data. A real build needs an approved library.
"""

import hashlib
import hmac

from fzkml_common import ContractError

_TAG = 32


class KeyRing:
    """One key per object, held only on the local side. Destroying it makes every copy unreadable."""

    def __init__(self, secret: bytes) -> None:
        if len(secret) < 32:
            raise ContractError("weak_key")
        self._secret = secret
        self._lost: set[str] = set()

    def _key(self, use: str, item: str) -> bytes:
        return hmac.new(self._secret, f"{use}\0{item}".encode(), hashlib.sha256).digest()

    def name(self, record: str) -> str:
        """The remote name of a record. Unlike the digest, it does not let anyone test a guess."""
        return self._key("name", record).hex()

    def destroy(self, name: str) -> None:
        self._lost.add(name)

    def _object_key(self, name: str) -> bytes:
        if name in self._lost:
            raise ContractError("key_missing")
        return self._key("object", name)

    @staticmethod
    def _mask(key: bytes, data: bytes) -> bytes:
        stream = hashlib.shake_256(b"mask" + key).digest(len(data))
        return bytes(left ^ right for left, right in zip(data, stream, strict=True))

    def seal(self, name: str, data: bytes) -> bytes:
        """The same data under the same name gives the same bytes, so a retry is not a conflict."""
        key = self._object_key(name)
        body = self._mask(key, data)
        return hmac.new(key, name.encode() + body, hashlib.sha256).digest() + body

    def open(self, name: str, sealed: bytes) -> bytes:
        key = self._object_key(name)
        tag, body = sealed[:_TAG], sealed[_TAG:]
        if not hmac.compare_digest(tag, hmac.new(key, name.encode() + body, hashlib.sha256).digest()):
            raise ContractError("object_corrupt")
        return self._mask(key, body)
