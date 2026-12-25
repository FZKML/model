"""Plan, transition and order fixtures."""

import tempfile
from pathlib import Path

from intake_support import IntakeWorld
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    with tempfile.TemporaryDirectory() as directory:
        world = IntakeWorld(Path(directory))
        source, acquisition = world.start()
        world.advance(acquisition, "publish")
        plan = world.plan(source)
        head = world.intake.head(acquisition)
        order = world.order(acquisition, "rollback")["record"]
        world.close()

    def broken(record: dict, field: str, value: object) -> bytes:  # type: ignore[type-arg]
        record = copy(record)
        record["payload"][field] = value
        return encode(reseal(record))

    bad = "invalid/schema_violation--"
    return {
        "valid/plan.json": encode(plan),
        "valid/transition-published.json": encode(head),
        "valid/order-rollback.json": encode(order),
        bad + "plain-http.json": broken(plan, "origin", "http://files.invalid/bundle"),
        bad + "credentials-in-origin.json": broken(plan, "origin", "https://u:p@files.invalid/bundle"),
        bad + "any-host.json": broken(plan, "allowed_hosts", ["*"]),
        bad + "destination-outside-quarantine.json": broken(plan, "destination", "/etc"),
        bad + "unknown-state.json": broken(head, "state", "TRUSTED"),
        bad + "order-cannot-publish.json": broken(order, "order", "publish"),
    }
