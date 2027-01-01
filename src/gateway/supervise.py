"""Run one provider call so that it can be given up on, even if it never reports progress.

The call runs in its own thread. Every check runs in the caller's thread, because the stores belong to it.
Python cannot end a thread, so a call that does not react is abandoned, and the result says so.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, SimpleQueue
from typing import Any

from fzkml_common import ContractError

Step = Callable[[], None]


@dataclass(frozen=True)
class Outcome:
    value: Any = None
    error: BaseException | None = None
    ended: str | None = None
    """Why the call was told to stop, if it was. Its value must then not be used."""
    abandoned: threading.Thread | None = None
    """The thread, if it had not stopped when this was returned."""


def supervise(work: Callable[[Step], Any], check: Step, until: float, *, poll: float, grace: float) -> Outcome:
    """``check`` raises to stop. It runs at every step, and every ``poll`` seconds without one.

    ``until`` is a limit on ``time.monotonic``, for when the clock that ``check`` reads stands still.
    """
    events: SimpleQueue[tuple[str, Any]] = SimpleQueue()
    given_up: list[str] = []

    def step() -> None:
        answer: SimpleQueue[str | None] = SimpleQueue()
        events.put(("step", answer))
        while True:
            try:
                code = answer.get(timeout=poll)
                break
            except Empty:
                if given_up:  # Nobody answers any more.
                    code = given_up[0]
                    break
        if code is not None:
            raise ContractError(code)

    def run() -> None:
        try:
            events.put(("done", (work(step), None)))
        except BaseException as error:  # Passed on to the caller, which decides.
            events.put(("done", (None, error)))

    thread = threading.Thread(target=run, daemon=True, name="provider-call")
    thread.start()
    ended: str | None = None
    give_up = 0.0
    while True:
        if ended is not None and time.monotonic() >= give_up:
            given_up.append(ended)
            return Outcome(ended=ended, abandoned=thread)
        limit = give_up if ended else min(until, time.monotonic() + poll)
        try:
            name, item = events.get(timeout=max(0.0, limit - time.monotonic()))
        except Empty:
            if ended is None:
                ended = _reason(check, until)
        else:
            if name == "done":
                value, error = item
                thread.join()
                return Outcome(value, error, ended or ("time_exceeded" if time.monotonic() >= until else None))
            ended = ended or _reason(check, until)
            item.put(ended)
        if ended and not give_up:
            give_up = time.monotonic() + grace


def _reason(check: Step, until: float) -> str | None:
    if time.monotonic() >= until:
        return "time_exceeded"
    try:
        check()
    except ContractError as error:
        return error.code
    return None
