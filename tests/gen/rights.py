"""Grant, request and decision fixtures. Well formed here does not mean authorized."""

from rights_support import RightsWorld
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    world = RightsWorld()
    source = world.source()
    grant = world.grant(source)
    request = world.ask(source)
    allowed = world.engine.decide(request, T1)
    denied = world.engine.decide(world.ask(source, operation="training"), T1)

    def broken(field: str, value: object) -> bytes:
        record = copy(grant)
        record["payload"][field] = value
        return encode(reseal(record))

    bad = "invalid/schema_violation--"
    return {
        "valid/grant.json": encode(grant),
        "valid/withdrawal.json": encode(world.withdraw(source, grant)),
        "valid/request.json": encode(request["record"]),
        "valid/decision-allow.json": encode(allowed),
        "valid/decision-deny-training.json": encode(denied),
        bad + "wildcard-operation.json": broken("operations", ["*"]),
        bad + "unknown-condition.json": broken("conditions", ["ask_nicely"]),
        bad + "no-principal.json": broken("principals", []),
        bad + "grant-by-name-only.json": broken("identity", "https://git.invalid/alpha"),
        "invalid/unknown_field--default-allow.json": broken("default", "allow"),
    }
