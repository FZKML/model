"""The place where an approved public-key signature replaces the HMAC stand-in.

This defines no algorithm. A suite is an adapter around somebody else's reviewed implementation of
a published standard. Until an owner approves one, reviews are authenticated by the stand-in of #5,
whoever can verify them can forge them, and every decision built on them says so.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from fzkml_common import ContractError, Record, canonical, seal, sha256, validate, verify
from trust_boundary import Authority, GovernanceStore, Principal

STATEMENT = "claim/attestation-1.0.0.json"
QUALIFICATION = "claim.signature_qualification"
STAND_IN_LIMIT = (
    "Reviews were authenticated by a shared-secret stand-in. Whoever can check them can forge them."
)
_DOMAIN = "fzkml.attestation.v1"

# What must be shown before a suite may be used. None of it is decided by this code.
REQUIREMENTS = {
    "standard_named": "A published standard, its parameters and security level are named.",
    "asymmetric": "Checking a signature does not give the ability to make one.",
    "implementation_pinned": "Name, version, digest and licence of the implementation are fixed.",
    "dependency_admitted": "The package passed acquisition and dependency review.",
    "vectors_accepted": "Every published positive vector is accepted.",
    "mutations_refused": "Altered messages, keys and signatures are refused, wrong lengths included.",
    "encodings_canonical": "Each signature has one accepted encoding, and weak keys are refused.",
    "signer_separated": "Private keys are held outside every process that verifies.",
    "key_ceremony_recorded": "Who made each key, where, and how its owner was identified.",
    "rotation_and_revocation_rehearsed": "A key was replaced and one was revoked in a rehearsal.",
    "side_channels_assessed": "Exposure of the signer to timing and fault attacks was assessed.",
    "independent_review": "Someone other than the implementer and adapter author reviewed all this.",
}


class Suite(Protocol):
    """Verification only. An object that can also sign does not belong here."""

    @property
    def name(self) -> str: ...

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool: ...


@dataclass(frozen=True)
class Vector:
    """A published case, cited by the caller."""

    name: str
    public_key: bytes
    message: bytes
    signature: bytes
    valid: bool = True


def message(suite: str, key_id: str, record_digest: str) -> bytes:
    """The exact bytes a signer signs. Naming suite and key stops reuse under another one."""
    return canonical(
        {"domain": _DOMAIN, "suite": suite, "key_id": key_id, "record": record_digest}
    )


def _accepts(suite: Suite, key: bytes, text: bytes, signature: bytes) -> bool:
    try:
        # Only True counts. A library that returns None or 1 for "fine" is a wrong adapter.
        return suite.verify(key, text, signature) is True
    except Exception:  # noqa: BLE001 - whatever a parser raises on hostile bytes, it is not valid
        return False


def probe(suite: Suite, vectors: Iterable[Vector]) -> list[dict[str, str]]:
    """Run published vectors and simple mutations of the valid ones. Returns what went wrong.

    An empty list is evidence for two requirements, ``vectors_accepted`` and
    ``mutations_refused``, and only for the cases given. It is not a security result.
    """
    items = list(vectors)
    if not any(item.valid for item in items) or all(item.valid for item in items):
        raise ContractError("vectors_missing", "valid and invalid vectors are both needed")
    wrong = []
    for item in items:
        if _accepts(suite, item.public_key, item.message, item.signature) != item.valid:
            wrong.append({"vector": item.name, "case": "accepted" if not item.valid else "refused"})
        if not item.valid:
            continue
        cases = {
            "message_extended": (item.public_key, item.message + b"\0", item.signature),
            "signature_empty": (item.public_key, item.message, b""),
            "signature_extended": (item.public_key, item.message, item.signature + b"\0"),
            "signature_truncated": (item.public_key, item.message, item.signature[:-1]),
            "key_empty": (b"", item.message, item.signature),
            "key_truncated": (item.public_key[:-1], item.message, item.signature),
        }
        for position in range(len(item.signature)):
            cases[f"signature_byte_{position}"] = (
                item.public_key, item.message, _flip(item.signature, position))
        for position in range(len(item.public_key)):
            cases[f"key_byte_{position}"] = (
                _flip(item.public_key, position), item.message, item.signature)
        wrong += [
            {"vector": item.name, "case": name}
            for name, case in cases.items() if _accepts(suite, *case)
        ]
    return wrong


def _flip(data: bytes, position: int) -> bytes:
    return data[:position] + bytes([data[position] ^ 1]) + data[position + 1 :]


def qualification(
    suite: str,
    implementation: dict[str, str],
    findings: dict[str, tuple[str, str | None]],
    *,
    actor: dict[str, str],
    now: str,
    policy_epoch: int,
) -> Record:
    """Seal the state of every requirement. The producer never approves, so this decides nothing.

    ``findings`` maps a requirement to its state and the digest of the evidence. What is left
    out is ``unknown``.
    """
    if not set(findings) <= set(REQUIREMENTS):
        raise ContractError("unknown_requirement")
    rows = []
    for name in REQUIREMENTS:
        state, evidence = findings.get(name, ("unknown", None))
        if state == "met" and evidence is None:
            raise ContractError("evidence_missing", name)
        rows.append({"requirement": name, "state": state, "evidence": evidence})
    open_rows = sorted(row["requirement"] for row in rows if row["state"] != "met")
    return seal(
        kind=QUALIFICATION,
        subject_id=f"claim:signature:{sha256(suite.encode())[7:39]}",
        payload={
            "schema_version": "1.0.0",
            "suite": suite,
            "implementation": implementation,
            "requirements": rows,
        },
        purpose="evidence",
        actor=actor,
        policy_epoch=policy_epoch,
        created_at=now,
        outcome="NO_DECISION",
        reasons=[f"open_{name}" for name in open_rows] or ["approval_missing"],
        invalidated_by=["implementation_changed", "requirements_changed", "vulnerability_reported"],
    )


class AttestedAuthority(Authority):
    """The rules of #5 with public-key signatures in place of the shared secret.

    ``approved`` holds digests of qualification records that an owner accepted. It comes from
    the deployment's own configuration, never from a record, a request or a repository.
    """

    qualified = True

    def __init__(
        self, store: GovernanceStore, suite: Suite, record: Record, approved: frozenset[str]
    ) -> None:
        if verify(record)["envelope"]["kind"] != QUALIFICATION:
            raise ContractError("wrong_kind")
        if record["payload"]["suite"] != suite.name:
            raise ContractError("suite_mismatch")
        rows = {row["requirement"]: row["state"] for row in record["payload"]["requirements"]}
        if rows != dict.fromkeys(REQUIREMENTS, "met"):
            raise ContractError("suite_not_qualified")
        self._qualification = record["envelope"]["digest"]
        if self._qualification not in approved:
            raise ContractError("suite_not_approved")
        super().__init__(store)
        self._suite = suite

    def enroll(self, principal: Principal, key_id: str, secret: bytes, expires_at: str) -> None:
        """``secret`` is the public key here. The base class keeps it and applies its rules."""
        super().enroll(principal, key_id, secret, expires_at)

    def sign(self, key_id: str, record: Record) -> dict[str, Any]:
        raise ContractError("signer_is_elsewhere")

    def verify(self, statement: Any, *, kind: str, role: str, now: str) -> Principal:
        validate(statement, STATEMENT)
        if self.store.is_revoked(self._qualification):
            raise ContractError("suite_revoked")
        auth, record = statement["auth"], statement["record"]
        verify(record)
        key = self._keys.get(auth["key_id"])
        if key is None or auth["suite"] != self._suite.name:
            raise ContractError("unauthenticated")
        text = message(auth["suite"], auth["key_id"], record["envelope"]["digest"])
        if not _accepts(self._suite, key.secret, text, bytes.fromhex(auth["signature"])):
            raise ContractError("unauthenticated")
        # The signature holds. Kind, role, revocation and time are judged by the one place that
        # does so. It wants its own authenticator, which is made here and never leaves.
        inner = {
            "record": record,
            "auth": {
                "key_id": auth["key_id"],
                "mac": self._mac(key.secret, auth["key_id"], record),
            },
        }
        return super().verify(inner, kind=kind, role=role, now=now)
