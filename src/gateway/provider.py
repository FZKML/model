"""What the gateway needs from a backend, whatever carries the bytes."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .messages import Message


@dataclass(frozen=True)
class Identity:
    """What is really loaded and where. ``None`` means the backend cannot prove it."""

    route: str
    destination: str
    backend: str
    backend_version: str
    served_name: str
    build_digest: str | None
    tokenizer_digest: str | None
    template_digest: str | None
    context_tokens: int


@dataclass(frozen=True)
class Call:
    served_name: str
    messages: tuple[Message, ...] = field(repr=False)
    tools: tuple[dict[str, Any], ...]
    response: list[dict[str, Any]] | None
    max_output_tokens: int
    temperature_milli: int
    seed: int


@dataclass(frozen=True)
class ToolCall:
    id: str = field(repr=False)
    name: str
    arguments: str = field(repr=False)


@dataclass(frozen=True)
class Reply:
    identity: Identity
    finish: str
    text: str = field(repr=False)
    tool_calls: tuple[ToolCall, ...]
    input_tokens: int
    output_tokens: int


class Provider(Protocol):
    boundary: str
    """``mock`` or ``network``. The gateway accepts only ``mock``."""

    def describe(self) -> Identity: ...

    def count(self, call: Call, step: Callable[[], None]) -> int:
        """Exact prompt tokens after the chat template, or raise. Never an estimate. ``step`` as below."""

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        """Generate once. Call ``step`` often; if it raises, stop and let it pass."""
