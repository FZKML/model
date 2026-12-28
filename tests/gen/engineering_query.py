"""An answer, an abstention and defects, all from the invented example world."""

from collections.abc import Callable
from typing import Any

from engineering_support import SUM, Asker
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    desk = Asker()
    answer = desk.ask("definition", SUM)

    def broken(change: Callable[[Any], None]) -> bytes:
        changed = copy(answer)
        change(changed["payload"])
        return encode(reseal(changed))

    return {
        "valid/answer-definition.json": encode(answer),
        "valid/answer-regression.json": encode(desk.ask("regression", "half_even", "r2", "r1")),
        "valid/answer-ambiguous.json": encode(desk.ask("definition", "checked_sum")),
        "invalid/schema_violation--branch-as-commit.json": broken(
            lambda p: p["items"][0]["citation"].update(commit="main")),
        "invalid/schema_violation--answer-without-items.json": broken(lambda p: p.update(items=[])),
        "invalid/schema_violation--text-as-instruction.json": broken(lambda p: p.update(treat_as="instruction")),
        "invalid/unknown_field--accepted.json": broken(lambda p: p.update(accepted=True)),
        "invalid/schema_violation--item-without-source.json": broken(lambda p: p["items"][0].update(source="")),
    }
