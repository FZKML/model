"""Capability and request record fixtures. Valid here means well formed, never authorized."""

from support import copy, encode, reseal
from trust_support import World


def build() -> dict[str, bytes]:
    world = World()
    capability = world.capability()
    request = world.request(capability)["record"]
    review = world.review()["record"]
    capability = capability["record"]
    world.close()
    widened = copy(capability)
    widened["payload"]["also_allow"] = "external_inference"
    missing = copy(capability)
    del missing["payload"]["expires_at"]
    wildcard = copy(capability)
    wildcard["payload"]["resource"]["digest"] = "*"
    return {
        "valid/capability-without-authentication.json": encode(capability),
        "valid/request.json": encode(request),
        "valid/review.json": encode(review),
        "invalid/unknown_field--widened-capability.json": encode(reseal(widened)),
        "invalid/schema_violation--capability-without-expiry.json": encode(reseal(missing)),
        "invalid/schema_violation--wildcard-resource.json": encode(reseal(wildcard)),
    }
