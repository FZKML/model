"""Inference record fixtures. Valid here means well formed, never authorized or accurate."""

from gateway import Message, Recovery
from gateway_support import ANSWER, LOOKUP, PUBLIC, GatewayWorld
from support import copy, digest, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    world = GatewayWorld()
    profile = world.profile()
    messages = (Message("user", "hello", PUBLIC),)
    request = world.ask_model(profile, messages, tools=["lookup"], response=ANSWER)
    answered = world.run()
    completed = answered.record
    unknown = world.run(RuntimeError("x"))
    failed = unknown.record
    refused = world.run(tools=["shell"]).record
    world.host()
    hosted = world.profile()["record"]
    settled, indeterminate = answered.attempt, unknown.attempt
    created = world.ledger.history("inference.attempt")[0]
    head = indeterminate["envelope"]["subject"]["id"]
    usage = {"input_tokens": 2, "output_tokens": 4, "output_bytes": 9, "cost_microunits": 15}
    reconciled = Recovery(world.gateway()).reconcile(head, usage, digest("e"), T1)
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
        "valid/attempt-created.json": encode(created),
        "valid/attempt-settled.json": encode(settled),
        "valid/attempt-indeterminate.json": encode(indeterminate),
        "valid/attempt-reconciled.json": encode(reconciled),
        # Unknown usage may not look like a settled attempt, and an open one has none yet.
        "invalid/schema_violation--settled-without-usage.json": broken(settled, usage=None, settled_by=None),
        "invalid/schema_violation--indeterminate-with-usage.json": broken(indeterminate, usage=usage, settled_by="gateway"),
        "invalid/schema_violation--generation-before-it-was-asked.json": broken(created, generation="done"),
        "invalid/schema_violation--reconciled-without-evidence.json": broken(reconciled, evidence=None),
        "invalid/unknown_field--partial-text-in-attempt.json": broken(indeterminate, partial="synthetic"),
        "invalid/schema_violation--unknown-route.json": broken(profile["record"], route="auto"),
        "invalid/schema_violation--open-tool-argument.json": broken(profile["record"], tools=[free]),
        "invalid/schema_violation--empty-response-shape.json": broken(request, response=[]),
        "invalid/unknown_field--fallback.json": broken(profile["record"], fallback="hosted"),
        "invalid/unknown_field--prompt-text.json": broken(request, prompt="synthetic"),
        "invalid/unknown_field--answer-in-receipt.json": broken(completed, text="synthetic"),
        "invalid/unknown_field--provider-error-text.json": broken(failed, error="synthetic"),
    }
