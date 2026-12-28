"""A complete provider without a model. Its answers are scripted, so they show nothing about quality."""

from collections.abc import Callable, Iterable
from dataclasses import replace

from .provider import Call, Identity, Reply, ToolCall


class MockProvider:
    """Counts one token for each word, and answers from a script, or by repeating the last message."""

    boundary = "mock"

    def __init__(self, identity: Identity, script: Iterable[Reply | str | ToolCall | Exception] = ()) -> None:
        self.identity = identity
        self.script = list(script)
        self.calls: list[Call] = []
        self.seen: list[Call] = []

    def describe(self) -> Identity:
        return self.identity

    def count(self, call: Call, step: Callable[[], None] = lambda: None) -> int:
        self.seen.append(call)
        step()
        return sum(len(item.text.split()) for item in call.messages)

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        self.calls.append(call)
        answer = self.script.pop(0) if self.script else call.messages[-1].text
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Reply):
            step()
            return answer
        if isinstance(answer, ToolCall):
            step()
            return Reply(self.identity, "tool_calls", "", (answer,), self.count(call), 1)
        words = answer.split()
        kept: list[str] = []
        for word in words[:call.max_output_tokens]:
            step()
            kept.append(word)
        finish = "stop" if len(kept) == len(words) else "length"
        text = answer if finish == "stop" else " ".join(kept)
        return replace(
            Reply(self.identity, finish, text, (), self.count(call), 0), output_tokens=len(kept)
        )
