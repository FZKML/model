"""Pinned Core reference profiles and a separate toy dense adapter arithmetic profile."""

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from fzkml_common import ContractError, sha256

CORE_REVISION = "be58dabcccb14a24127929b767bc0741550e29b1"
V1 = "fzkml-protected-aggregation-v1"
V2 = "fzkml-protected-aggregation-v2"
V3 = "fzkml-protected-aggregation-v3-candidate"
TOY = "synthetic-dense-round-v1"
CORE_ENCODING = "dense-rne-offset80-v1"
TOY_ENCODING = "synthetic-dense-rne-v1"


@dataclass(frozen=True)
class Profile:
    source_path: str | None
    source_digest: str | None
    disposition: str
    encoding: str
    representation: str
    input_bound: int
    release_bound: int
    weight_limit: int

    @property
    def source(self) -> dict[str, str] | None:
        if self.source_path is None or self.source_digest is None:
            return None
        return {"revision": CORE_REVISION, "path": self.source_path, "digest": self.source_digest}


PROFILES = {
    V1: Profile("specs/aggregation-v1.json", "sha256:7f0dd95e86275f3979ef72fd951d6aec77df366b76d6aa1af985b2d7a425a107",
                "historical", CORE_ENCODING, "full_state_scalar", 80, 80, 4),
    V2: Profile("specs/aggregation-v2.json", "sha256:bd5192eed652219c622aea4f3d840838d0045086e14caf9ffca3819dc6fd12ce",
                "core_research", CORE_ENCODING, "full_state_scalar", 80, 32, 4),
    V3: Profile("specs/aggregation-v3-candidate.json",
                "sha256:f187b62fedc8909598c280055ea0be543cd4b0c222304524a9d51934af11e49e",
                "inactive_candidate", CORE_ENCODING, "full_state_scalar", 80, 32, 4),
    TOY: Profile(None, None, "synthetic_math_only", TOY_ENCODING, "dense_adapter", 80, 80, 16),
}


def protocol_profile(version: str, *, spec_bytes: bytes | None = None) -> Profile:
    """Resolve the precise profile, optionally checking a supplied copy of its Core spec."""
    if type(version) is not str or version not in PROFILES:
        raise ContractError("unknown_protocol")
    profile = PROFILES[version]
    if spec_bytes is not None and (type(spec_bytes) is not bytes or sha256(spec_bytes) != profile.source_digest):
        raise ContractError("spec_identity_mismatch")
    return profile


def validate_context(context: dict[str, Any]) -> Profile:
    profile = protocol_profile(context["protocol"])
    if context["source"] != profile.source:
        raise ContractError("spec_identity_mismatch")
    if context["representation"] != profile.representation or context["encoding"] != profile.encoding:
        raise ContractError("unsupported_representation")
    clients = context["clients"]
    recipients = context["recipients"]
    names = [entry["id"] for entry in clients]
    if len(set(names)) != len(names) or set(names).intersection(recipients):
        raise ContractError("duplicate_participant")
    if len({entry["eligibility"] for entry in clients}) != len(clients):
        raise ContractError("duplicate_eligibility")
    if any(entry["weight"] > profile.weight_limit for entry in clients):
        raise ContractError("weight_outside_profile")
    if len(recipients) != 3 or context["threshold"] != 2:
        raise ContractError("threshold_mismatch")
    if context["protocol"] == TOY:
        if (len(context["shape"]) != 2 or context["adapter_target"] is None
                or context["key_epoch"] is not None or context["proof_key"] is not None):
            raise ContractError("unsupported_representation")
        return profile
    if len(clients) != 3:
        raise ContractError("participant_count_mismatch")
    if context["shape"] != [1] or context["scale"] != 16 or context["adapter_target"] is not None:
        raise ContractError("unsupported_representation")
    epoch = context["key_epoch"]
    version = context["protocol"]
    valid_epoch = {V1: epoch in (1, 2), V2: epoch in (3, 4), V3: epoch is not None and epoch >= 5}
    if not valid_epoch[version] or context["proof_key"] is None:
        raise ContractError("key_epoch_mismatch")
    if version != V1 and ((context["round"] == 0) != (context["parent_release"] is None)):
        raise ContractError("parent_release_mismatch")
    return profile


def quantize(value: Fraction, *, scale: int, bound: int) -> int:
    """Quantize an exact rational with one nearest-even rounding."""
    if (not isinstance(value, Fraction) or type(scale) is not int or not 1 <= scale <= 65536
            or type(bound) is not int or not 1 <= bound <= 80):
        raise ContractError("invalid_quantization")
    encoded = round(value * scale)
    if abs(encoded) > bound:
        raise ContractError("quantization_overflow")
    return encoded


def weighted_mean(
    rows: list[tuple[int, list[int]]], *, width: int, profile: Profile
) -> tuple[tuple[Fraction, ...], tuple[int, ...]]:
    """Compute an independent exact mean of bounded synthetic fixed-point vectors."""
    if type(width) is not int or not 1 <= width <= 64:
        raise ContractError("invalid_vector_shape")
    if not 2 <= len(rows) <= 8 or (profile.source is not None and len(rows) != 3):
        raise ContractError("participant_count_mismatch")
    for weight, vector in rows:
        if type(weight) is not int or not 1 <= weight <= profile.weight_limit:
            raise ContractError("weight_outside_profile")
        validate_vector(vector, width=width, bound=profile.input_bound)
    total = sum(weight for weight, _ in rows)
    exact = tuple(Fraction(sum(weight * vector[col] for weight, vector in rows), total) for col in range(width))
    return exact, tuple(round(value) for value in exact)


def validate_vector(vector: list[int], *, width: int, bound: int) -> None:
    if type(vector) is not list or len(vector) != width:
        raise ContractError("invalid_vector_shape")
    if any(type(value) is not int or abs(value) > bound for value in vector):
        raise ContractError("update_outside_profile")
