"""Who may say what. Authority comes from enrolment and a key, never from content."""

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, parse_time, validate, verify

from .store import GovernanceStore

_DOMAIN = b"fzkml.statement.v1\n"

Statement = dict[str, Any]


@dataclass(frozen=True)
class Principal:
    id: str
    plane: str
    roles: frozenset[str]
    controller: str
    """The person or organization behind it. Two sessions of one author share this."""
    expires_at: str


@dataclass(frozen=True)
class _Key:
    principal: Principal
    secret: bytes
    expires_at: str


class Authority:
    """Verifies statements with HMAC-SHA256.

    HMAC is a synthetic stand-in: whoever can verify can also forge. Use asymmetric
    signatures and protected keys before any real deployment.
    """

    def __init__(self, store: GovernanceStore) -> None:
        self.store = store
        self._keys: dict[str, _Key] = {}

    def enroll(self, principal: Principal, key_id: str, secret: bytes, expires_at: str) -> None:
        parse_time(principal.expires_at)
        parse_time(expires_at)
        if key_id in self._keys or len(secret) < 32:
            raise ContractError("invalid_enrolment")
        if any(
            key.principal.id == principal.id and key.principal != principal
            for key in self._keys.values()
        ):
            raise ContractError("invalid_enrolment")
        self.store.remember_controller(principal.id, principal.controller)
        self._keys[key_id] = _Key(principal, secret, expires_at)

    def sign(self, key_id: str, record: Record) -> Statement:
        """Test helper standing in for a signer that holds its own key."""
        return {
            "record": record,
            "auth": {"key_id": key_id, "mac": self._mac(self._keys[key_id].secret, key_id, record)},
        }

    @staticmethod
    def _mac(secret: bytes, key_id: str, record: Record) -> str:
        message = _DOMAIN + key_id.encode() + b"\n" + record["envelope"]["digest"].encode()
        return hmac.new(secret, message, hashlib.sha256).hexdigest()

    def principal(self, principal_id: str) -> Principal:
        """An enrolled principal, even after revocation. Says nothing about current authority."""
        for key in self._keys.values():
            if key.principal.id == principal_id:
                return key.principal
        raise ContractError("unknown_principal")

    def key_owner(self, key_id: str) -> Principal:
        if key_id not in self._keys:
            raise ContractError("unknown_key")
        return self._keys[key_id].principal

    def controllers(self, principals: Iterable[str]) -> set[str]:
        """Everyone ever enrolled as the controller of any of these, restarts included."""
        return self.store.controllers(principals)

    def require_live(self, key_id: str, *, principal: str, role: str, now: str) -> Principal:
        """Check again that a key which authenticated something earlier still may."""
        parse_time(now)
        key = self._keys.get(key_id)
        if key is None:
            raise ContractError("unknown_key")
        self._refuse_dead(key_id, key, now)
        if key.principal.id != principal:
            raise ContractError("actor_mismatch")
        if role not in key.principal.roles:
            raise ContractError("role_not_held")
        return key.principal

    def _refuse_dead(self, key_id: str, key: _Key, now: str) -> None:
        if self.store.is_revoked(f"key:{key_id}") or self.store.is_revoked(key.principal.id):
            raise ContractError("revoked")
        if now >= key.expires_at or now >= key.principal.expires_at:
            raise ContractError("expired_authority")

    def verify(self, statement: Any, *, kind: str, role: str, now: str) -> Principal:
        """Return the authenticated principal, or raise."""
        parse_time(now)
        validate(statement, "trust/statement-1.0.0.json")
        record, auth = statement["record"], statement["auth"]
        verify(record)
        envelope = record["envelope"]
        if envelope["kind"] != kind:
            raise ContractError("wrong_statement_kind")
        key = self._keys.get(auth["key_id"])
        if key is None:
            raise ContractError("unauthenticated")
        if not hmac.compare_digest(auth["mac"], self._mac(key.secret, auth["key_id"], record)):
            raise ContractError("unauthenticated")
        principal = key.principal
        if self.store.is_revoked(envelope["digest"]):
            raise ContractError("revoked")
        self._refuse_dead(auth["key_id"], key, now)
        if envelope["actor"]["id"] != principal.id or envelope["actor"]["role"] != role:
            raise ContractError("actor_mismatch")
        if role not in principal.roles:
            raise ContractError("role_not_held")
        if envelope["created_at"] > now:
            raise ContractError("issued_in_future")
        return principal
