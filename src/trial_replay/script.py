"""What a written provider says on each attempt, and what that attempt is said to have used."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from fzkml_common import Record, parse_time
from gateway.adapters import HttpRequest, HttpResponse


@dataclass(frozen=True)
class Step:
    """One attempt. Every number is invented, and None means that nobody knows it."""

    answer: HttpResponse | Exception = field(repr=False)
    prompt_tokens: int
    """What the backend counts for the prompt before it answers."""
    elapsed_ms: int | None = None
    peak_bytes: int | None = None
    accelerator_bytes: int | None = None
    load_ms: int | None = None
    """Loading the model. It counts for the first call of an arm only, because the others start warm."""
    generation_ms: int | None = None
    """From the first token to the last."""


@dataclass(frozen=True)
class Review:
    """The time and cost of looking at one answer. It carries no decision, so it cannot accept anything."""

    seconds: int | None = None
    cost_micros: int | None = None


class Clock:
    """Stands still, except when a written answer says that it took time."""

    def __init__(self, start: str) -> None:
        self._start = parse_time(start)
        self._passed = 0

    def __call__(self) -> str:
        return (self._start + timedelta(milliseconds=self._passed)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def advance(self, milliseconds: int) -> None:
        self._passed += milliseconds

    def reset(self) -> None:
        """Every attempt starts at the same moment, so the order of attempts changes nothing."""
        self._passed = 0


def completion(profile: Record, text: str, *, prompt_tokens: int, output_tokens: int, finish: str = "stop") -> HttpResponse:
    """A reply in the shape that the local backends document."""
    said = profile["payload"]
    return HttpResponse(200, said["destination"], json.dumps({
        "id": "written", "object": "chat.completion", "model": said["served_name"],
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
        "usage": {
            "prompt_tokens": prompt_tokens, "completion_tokens": output_tokens, "total_tokens": prompt_tokens + output_tokens,
        },
    }, sort_keys=True).encode())


def timed(step: Step, clock: Clock) -> Callable[[HttpRequest], HttpResponse]:
    def answer(request: HttpRequest) -> HttpResponse:
        clock.advance(step.elapsed_ms or 0)
        if isinstance(step.answer, Exception):
            raise step.answer
        return step.answer
    return answer
