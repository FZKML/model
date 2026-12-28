"""Questions with cited answers, questions without one, and answers that stop holding. Synthetic."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record

from .world import World

EXAMPLES = Path(__file__).with_name("examples")
WORLD, REPLAY = EXAMPLES / "world.json", EXAMPLES / "replay.json"
CORE, OS = "example.invalid/synthetic/core", "example.invalid/synthetic/os"
SUM = f"{CORE}#item:calc::checked_sum"
QUESTIONS = (
    ("Where is Core's checked_sum?", "definition", SUM, "r1", None),
    ("Which checked_sum? Core and OS both have one.", "definition", "checked_sum", "r1", None),
    ("Which rule does half_even implement?", "specifications", "half_even", "r1", None),
    ("What does the OS frame code depend on?", "dependencies", "frames_needed", "r2", None),
    ("Who uses checked_sum, and which tests reach it?", "affected", SUM, "r1", None),
    ("What supports the overflow claim?", "evidence", "claim:sum-refuses-overflow", "r1", None),
    ("Does a paper's word support the privacy claim?", "evidence", "claim:sum-hides-inputs", "r1", None),
    ("Is the rounding claim settled?", "evidence", "claim:half-even-is-exact", "r1", None),
    ("What happened to half_even?", "changes", "half_even", "r2", "r1"),
    ("What does changing checked_sum put at risk?", "regression", SUM, "r2", "r1"),
    ("What does the rename put at risk?", "regression", "half_even", "r2", "r1"),
    ("Does the overflow claim still hold afterwards?", "evidence", "claim:sum-refuses-overflow", "r2", None),
    ("What is missing for ties_even?", "gaps", "ties_even", "r2", "r1"),
    ("A symbol this caller may not read.", "definition", "zebrafinch_budget", "r2", None),
    ("A symbol that does not exist.", "definition", "no_such_symbol", "r2", None),
)


def request(
    world: World, question: str, symbol: str | None, core: str = "r2", base: str | None = None,
    **changes: Any,
) -> dict[str, Any]:
    session = world.data["session"]
    return {
        "schema_version": "1.0.0", "question": question, "caller": session["principal"],
        "purpose": session["purpose"], "audience": session["audience"], "destination": "reader",
        "repositories": [
            {"id": CORE, "commit": world.commits[CORE, core],
             "base": world.commits[CORE, base] if base else None},
            {"id": OS, "commit": world.commits[OS, "r1"], "base": None},
        ],
        "symbol": symbol, **changes,
    }


def summary(answer: Record) -> dict[str, Any]:
    payload = answer["payload"]

    def line(item: dict[str, Any]) -> str:
        cited = item["citation"]
        first, last = cited["span"]
        subject = item["subject"].split("#", 1)[-1]
        return (
            f"{item['role']} [{item['status']}] {subject} at {cited['repository'].split('/')[-1]}"
            f"@{cited['commit'][:10]}:{cited['path']}:{first}-{last}"
        )

    return {
        "status": payload["status"],
        "reason": answer["envelope"]["decision"]["reasons"][0],
        "cited": [line(item) for item in payload["items"]],
        "must_not_assume": [
            row["code"] + (f": {row['subject'].split('#', 1)[-1]}" if row["subject"] else "")
            for row in payload["findings"]
        ],
    }


def _moved(world: World) -> None:
    world.workspace.refs.observe(CORE, "main", "f" * 40, {world.commits[CORE, "r2"]})


EVENTS: tuple[tuple[str, Callable[[World], None]], ...] = (
    ("nothing happens", lambda world: None),
    ("the right to src/lib.rs is withdrawn", lambda w: w.withdraw_right(CORE, "src/lib.rs")),
    ("the base commit is withdrawn", lambda w: w.workspace.withdraw(CORE, w.commits[CORE, "r1"])),
    ("main moves on", _moved),
)


def replay() -> dict[str, Any]:
    world = World.load(WORLD.read_bytes())
    access = world.access()
    answers = []
    for text, question, symbol, core, base in QUESTIONS:
        asked = request(world, question, symbol, core, base)
        answers.append({"question": text, **summary(world.engine.ask(access, asked, world.now))})
    after = []
    for name, event in EVENTS:
        world = World.load(WORLD.read_bytes())
        access = world.access()
        asked = request(world, "regression", SUM, "r2", "r1")
        answer = world.engine.ask(access, asked, world.now)
        event(world)
        try:
            world.engine.check(access, asked, answer, world.now)
            state = "still holds"
        except ContractError as error:
            state = error.code
        after.append({"event": name, "earlier_answer": state})
    return {"answers": answers, "afterwards": after}
