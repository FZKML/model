"""Check that the register's owner really confirmed this register and this layout."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fzkml_common import ContractError, canonical, parse_time, sha256
from trust_boundary import Authority

CONFIRMATION = "register.confirmation"
ROLE = "register_owner"
MAX_AGE = timedelta(days=30)


@dataclass(frozen=True)
class Confirmed:
    """What the owner confirmed. Ask ``confirm`` again before using it at a later time."""

    register_id: str
    version: int
    layout: str
    statement: str


def layout_digest(profile: dict[str, Any]) -> str:
    """The profile without the field that points back at the confirmation."""
    return sha256(canonical({key: item for key, item in profile.items() if key != "owner_confirmation"}))


def confirm(authority: Authority, statement: Any, profile: dict[str, Any], now: str) -> Confirmed:
    """Return what is confirmed now, or raise. The flag inside a profile is only a claim."""
    owner = authority.verify(statement, kind=CONFIRMATION, role=ROLE, now=now)
    if owner.plane != "governance":
        raise ContractError("owner_outside_governance")
    envelope, body = statement["record"]["envelope"], statement["record"]["payload"]
    if envelope["policy_epoch"] != authority.store.epoch:
        raise ContractError("stale_policy_epoch")
    if envelope["decision"]["outcome"] != "PASS":
        raise ContractError("not_confirmed")
    if parse_time(body["expires_at"]) - parse_time(envelope["created_at"]) > MAX_AGE:
        raise ContractError("lifetime_exceeded")
    if now >= body["expires_at"]:
        raise ContractError("confirmation_expired")
    claim = {"confirmed": True, "statement": envelope["digest"]}
    if profile["owner_confirmation"] != claim or (body["register_id"], body["layout"]) != (
        profile["register_id"], layout_digest(profile)
    ):
        raise ContractError("confirmation_mismatch")
    return Confirmed(body["register_id"], body["version"], body["layout"], envelope["digest"])
