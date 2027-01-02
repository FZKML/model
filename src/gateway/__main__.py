"""Ask an invented Core and OS a question, offline, with a mock model that only copies lines.

    ask FILE        one question; statements with quotes, or the reason why there are none
    demo            questions over two revisions of both, and what happens if something changes in between
    local-rehearsal one explicitly enabled synthetic local-runtime attempt
"""

import argparse
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from engineering_query.demo import EVENTS, QUESTIONS, SUM, WORLD, request
from fzkml_common import ContractError, loads

from .answering import Answer
from .desk import Desk
from .operator import BACKENDS, rehearse
from .statements import Passage

SHOWN = (0, 1, 2, 3, 7, 8, 10, 13)


def _plain(text: str) -> str:
    """Repository text cannot move the cursor or hide itself in a terminal."""
    return text.encode("unicode_escape").decode("ascii")


def _states(passage: Passage) -> str:
    return f" [{', '.join(passage.states)}]" if passage.states else ""


def lines(answer: Answer) -> list[str]:
    """What a reader sees. The mode comes first, so that found text is not taken for an answer."""
    shown = [f"{answer.mode}: {answer.reason}"]
    for statement in answer.statements:
        shown.append(f"- {_plain(statement.text)}")
        for quote in statement.quotes:
            cited = quote.passage.citation
            at = f"{cited['repository']}@{cited['commit']} {cited['path']}:{quote.lines[0]}-{quote.lines[1]}"
            shown.append(f"    {_plain(at)}{_states(quote.passage)}")
            shown += [f"    | {_plain(line)}" for line in quote.text.split("\n")]
    if answer.statements:
        shown.append("Each quote stands at its place. Whether a statement follows from its quotes was not checked.")
    if answer.passages:
        shown.append("No model answered. These passages were found, and nobody has read them for you:")
        for passage in answer.passages:
            cited = passage.citation
            first, last = cited["span"]
            at = f"{cited['repository']}@{cited['commit']} {cited['path']}:{first}-{last}"
            shown.append(f"- {_plain(at)}{_states(passage)}")
            shown += [f"    | {_plain(line)}" for line in passage.text.split("\n")]
    if answer.do_not_assume:
        shown.append(f"Not established: {', '.join(answer.do_not_assume)}")
    left = answer.record["payload"]["passages_left_out"]
    if left:
        shown.append(f"{left} more passages did not fit, and are missing here.")
    return shown


def fresh() -> Desk:
    data = loads(WORLD.read_bytes())
    assert isinstance(data, dict)
    return Desk(data)


def comparable(answer: Answer) -> dict[str, Any]:
    """The record without its times. Two runs of one question must agree on the rest."""
    return {key: value for key, value in answer.record["payload"].items() if key != "milliseconds"}


@contextmanager
def offline_desk() -> Iterator[Desk]:
    desk = fresh()
    try:
        yield desk
    finally:
        desk.store.close()
        desk.ledger.close()


def demo() -> dict[str, Any]:
    answers = []
    with offline_desk() as desk:
        session = desk.session()
        for text, question, symbol, core, base in (QUESTIONS[number] for number in SHOWN):
            asked = desk.question(request(desk, question, symbol, core, base))
            answers.append({"question": text, "shown": lines(desk.answerer.answer(session, asked))})
    between = []
    for name, event in EVENTS:
        with offline_desk() as desk:
            session = desk.session()

            def watch(stage: str) -> None:
                if stage == "render":
                    event(desk)

            desk.answerer.watch = watch
            answer = desk.answerer.answer(session, desk.question(request(desk, "definition", SUM, "r2", "r1")))
            between.append({"event": name, "shown": lines(answer)})
    with offline_desk() as desk:
        small = desk.question(request(desk, "affected", SUM, "r1"), max_output_tokens=5, fallback="retrieval_only")
        fallback = desk.answerer.answer(desk.session(), small)
    return {
        "answers": answers, "something_happens_before_it_is_shown": between,
        "the_model_has_no_room_to_answer": lines(fallback),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="gateway", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ask").add_argument("question", type=Path)
    commands.add_parser("demo")
    local = commands.add_parser("local-rehearsal")
    local.add_argument("--backend", choices=BACKENDS, default="vllm")
    local.add_argument("--enable-synthetic", action="store_true")
    options = parser.parse_args()
    if options.command == "demo":
        print(json.dumps(demo(), indent=2))
        return 0
    try:
        if options.command == "local-rehearsal":
            with offline_desk() as desk:
                result = rehearse(desk, options.backend, enabled=options.enable_synthetic)
            print(json.dumps(result, sort_keys=True))
            return 0 if result["state"] == "COMPLETED" else 3
        question = loads(options.question.read_bytes())
        with offline_desk() as desk:
            answer = desk.answerer.answer(desk.session(), question)
    except ContractError as error:
        print(f"refused: {error.code}", file=sys.stderr)
        return 2
    except OSError:
        print("refused: unreadable_file", file=sys.stderr)
        return 2
    print("\n".join(lines(answer)))
    return 0 if answer.mode == "answered" else 3


if __name__ == "__main__":
    sys.exit(main())
