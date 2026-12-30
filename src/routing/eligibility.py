"""Request limits and live evidence consumed by the constrained routing matrix."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from fzkml_common import ContractError, parse_time

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Limits:
    context_tokens: int
    latency_ms: int
    cost_micros: int
    confidence_bps: int
    capabilities: frozenset[str]
    evidence_available: bool


@dataclass(frozen=True)
class HostBudget:
    identity: str
    ram_bytes: int
    accelerator_bytes: int
    expires_at: str


@dataclass(frozen=True)
class Profile:
    components: str
    host: str
    expires_at: str
    capabilities: frozenset[str]
    context_tokens: int
    p95_latency_ms: int
    max_cost_micros: int
    confidence_bps: int
    weights_bytes: int
    ram_bytes: int
    accelerator_bytes: int
    synthetic: bool = True


@dataclass(frozen=True)
class Eligibility:
    limits: Limits
    host: HostBudget | None
    profiles: Mapping[str, Profile]
    policy_epoch: int
    # The caller binds the accepted per-capability observation to the exact profile and current time.
    qualifies: Callable[[str, Profile, frozenset[str], str], bool]


def _numbers(*values: Any, minimum: int = 0) -> bool:
    return all(type(value) is int and value >= minimum for value in values)


def _digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _expires(when: str, now: str) -> bool:
    if not isinstance(when, str):
        return True
    try:
        return parse_time(when) <= parse_time(now)
    except ContractError:
        return True


def validate(rules: Eligibility) -> None:
    limits = rules.limits
    if (
        not _numbers(limits.context_tokens, limits.latency_ms, minimum=1)
        or not _numbers(limits.cost_micros, limits.confidence_bps, rules.policy_epoch)
        or limits.confidence_bps > 10_000 or type(limits.evidence_available) is not bool
        or not isinstance(limits.capabilities, frozenset) or not limits.capabilities
        or any(not isinstance(value, str) or not value for value in limits.capabilities)
    ):
        raise ContractError("invalid_route_limits")


def check(item: Mapping[str, Any], rules: Eligibility, now: str) -> tuple[str | None, int]:
    """Return a fixed refusal code or the qualified weight size for deterministic ranking."""
    limits, host = rules.limits, rules.host
    if item["placement"] != "local":
        return "local_only", 0
    if not limits.evidence_available:
        return "evidence_missing", 0
    if host is None or not _digest(host.identity) or not _numbers(host.ram_bytes, host.accelerator_bytes):
        return "host_unassessed", 0
    if _expires(host.expires_at, now):
        return "host_expired", 0
    profile = rules.profiles.get(item["arm"])
    if profile is None or profile.synthetic is not False:
        return "profile_unassessed", 0
    if profile.components != item["components"] or profile.host != host.identity:
        return "profile_mismatch", 0
    if _expires(profile.expires_at, now):
        return "profile_expired", 0
    if (
        not _numbers(profile.weights_bytes, profile.context_tokens, profile.p95_latency_ms, minimum=1)
        or not _numbers(profile.max_cost_micros, profile.confidence_bps, profile.ram_bytes, profile.accelerator_bytes)
        or profile.confidence_bps > 10_000 or profile.weights_bytes > profile.ram_bytes + profile.accelerator_bytes
        or not isinstance(profile.capabilities, frozenset)
    ):
        return "profile_unassessed", 0
    for fits, reason in (
        (limits.capabilities <= profile.capabilities, "capability_unqualified"),
        (limits.context_tokens <= profile.context_tokens, "context_exceeded"),
        (profile.ram_bytes <= host.ram_bytes and profile.accelerator_bytes <= host.accelerator_bytes, "host_capacity_exceeded"),
        (profile.p95_latency_ms <= limits.latency_ms, "latency_exceeded"),
        (profile.max_cost_micros <= limits.cost_micros, "budget_exceeded"),
        (profile.confidence_bps >= limits.confidence_bps, "confidence_insufficient"),
    ):
        if not fits:
            return reason, 0
    try:
        if rules.qualifies(item["evidence"], profile, limits.capabilities, now) is not True:
            return "capability_unqualified", 0
    except ContractError:
        return "capability_unqualified", 0
    return None, profile.weights_bytes
