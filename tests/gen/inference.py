"""Inference record fixtures. Valid here means well formed, never authorized or accurate."""

from typing import Any

from answers_support import settled
from engineering_query.demo import SUM, request as query
from gateway import Message, Recovery
from gateway.__main__ import fresh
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
    ended, indeterminate = answered.attempt, unknown.attempt
    created = world.ledger.history("inference.attempt")[0]
    head = indeterminate["envelope"]["subject"]["id"]
    usage = {"input_tokens": 2, "output_tokens": 4, "output_bytes": 9, "cost_microunits": 15}
    reconciled = Recovery(world.gateway()).reconcile(head, usage, digest("e"), T1)
    world.close()
    desk = settled(fresh())
    session = desk.session()

    def answer(question: str, symbol: str, **limits: object) -> Any:
        asked = desk.question(query(desk, question, symbol, "r1", None), **limits)
        # Whoever writes a fixture must get the same bytes again.
        record = copy(desk.answerer.answer(session, asked).record)
        record["payload"]["milliseconds"] = dict.fromkeys(record["payload"]["milliseconds"], 0)
        return reseal(record)

    shown = answer("definition", SUM)
    found = answer("definition", SUM, max_output_tokens=5, fallback="retrieval_only")
    abstained = answer("definition", "checked_sum")
    claimed = copy(shown)["payload"]["statements"]
    claimed[0]["support"] = "confirmed"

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
        "valid/attempt-settled.json": encode(ended),
        "valid/attempt-indeterminate.json": encode(indeterminate),
        "valid/attempt-reconciled.json": encode(reconciled),
        "valid/answer-answered.json": encode(shown),
        "valid/answer-retrieval-only.json": encode(found),
        "valid/answer-abstained.json": encode(abstained),
        # A model statement never comes with a fallback or an abstention, and nobody here judges support.
        "invalid/schema_violation--answered-without-statements.json": broken(shown, statements=[]),
        "invalid/schema_violation--abstained-with-statements.json": broken(abstained, statements=shown["payload"]["statements"]),
        "invalid/schema_violation--quote-taken-for-support.json": broken(shown, statements=claimed),
        "invalid/unknown_field--question-text.json": broken(shown, symbol="synthetic"),
        # Unknown usage may not look like a settled attempt, and an open one has none yet.
        "invalid/schema_violation--settled-without-usage.json": broken(ended, usage=None, settled_by=None),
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
