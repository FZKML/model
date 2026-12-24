"""Inference record fixtures. Valid here means well formed, never authorized or accurate."""

from gateway import Message
from gateway_support import ANSWER, LOOKUP, PUBLIC, GatewayWorld
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    world = GatewayWorld()
    profile = world.profile()
    messages = (Message("user", "hello", PUBLIC),)
    request = world.ask_model(profile, messages, tools=["lookup"], response=ANSWER)
    completed = world.run().record
    failed = world.run(RuntimeError("x")).record
    refused = world.run(tools=["shell"]).record
    world.host()
    hosted = world.profile()["record"]
    world.close()

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    free = copy(LOOKUP)
    free["arguments"][0]["type"] = "object"
    return {
        "valid/profile-local.json": encode(profile["record"]),
        "valid/profile-hosted.json": encode(hosted),
        "valid/request.json": encode(request),
        "valid/receipt-completed.json": encode(completed),
        "valid/receipt-failed.json": encode(failed),
        "valid/receipt-refused.json": encode(refused),
        "invalid/schema_violation--unknown-route.json": broken(profile["record"], route="auto"),
        "invalid/schema_violation--open-tool-argument.json": broken(profile["record"], tools=[free]),
        "invalid/schema_violation--empty-response-shape.json": broken(request, response=[]),
        "invalid/unknown_field--fallback.json": broken(profile["record"], fallback="hosted"),
        "invalid/unknown_field--prompt-text.json": broken(request, prompt="synthetic"),
        "invalid/unknown_field--answer-in-receipt.json": broken(completed, text="synthetic"),
        "invalid/unknown_field--provider-error-text.json": broken(failed, error="synthetic"),
    }
