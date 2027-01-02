"""Requests and replies of real backends, as bytes. Nothing here opens a connection.

Fields that would let a request choose another model, adapter, template or file are never sent.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from fzkml_common import ContractError

from .provider import Call, Identity, Reply, ToolCall
from .shapes import json_schema

MAX_REPLY_BYTES = 8 << 20


@dataclass(frozen=True)
class HttpRequest:
    method: str
    path: str
    body: bytes


@dataclass(frozen=True)
class HttpResponse:
    status: int
    destination: str
    """The address that answered, as the transport saw it. Not a header or a field of the reply."""
    body: bytes = field(repr=False)


class Transport(Protocol):
    def send(self, request: HttpRequest, step: Callable[[], None]) -> HttpResponse: ...


class TokenCounter(Protocol):
    """Counts exactly, on this machine, for a server that has no endpoint for it."""

    tokenizer_digest: str
    template_digest: str

    def count(self, call: Call) -> int: ...


class DisabledTransport:
    """The only transport in this repository."""

    def send(self, request: HttpRequest, step: Callable[[], None]) -> HttpResponse:
        raise ContractError("network_disabled")


@dataclass(frozen=True)
class Adapter:
    """One dialect of the OpenAI chat API."""

    backend: str
    limit_field: str = "max_tokens"
    structured: bool = True
    count_path: str | None = None
    count_field: str = ""
    extra: tuple[tuple[str, Any], ...] = ()

    def _prompt(self, call: Call) -> dict[str, Any]:
        """Everything that can change the prompt, so that counting and generating agree."""
        body: dict[str, Any] = {
            "model": call.served_name,
            "messages": [{"role": item.role, "content": item.text} for item in call.messages],
            **dict(self.extra),
        }
        if call.tools:
            body["tools"] = [
                {"type": "function", "function": {
                    "name": tool["name"], "parameters": json_schema(tool["arguments"]),
                }}
                for tool in call.tools
            ]
        if call.response is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "answer", "strict": True, "schema": json_schema(call.response),
            }}
        return body

    def completion(self, call: Call, *, streaming: bool = False) -> HttpRequest:
        if call.response is not None and not self.structured:
            raise ContractError("structured_output_unsupported")
        body = {
            **self._prompt(call), "stream": streaming, "seed": call.seed,
            "temperature": call.temperature_milli / 1000, self.limit_field: call.max_output_tokens,
        }
        if streaming:
            body["stream_options"] = {"include_usage": True}
        return HttpRequest("POST", "/v1/chat/completions", _encode(body))

    def counting(self, call: Call) -> HttpRequest:
        if self.count_path is None:
            raise ContractError("token_count_unavailable")
        return HttpRequest("POST", self.count_path, _encode(self._prompt(call)))

    def counted(self, data: bytes) -> int:
        return _count(_decode(data).get(self.count_field))

    def reply(self, data: bytes, identity: Identity) -> Reply:
        """Read one complete reply. ``identity`` is what the launcher verified, not the server's word."""
        value = _decode(data)
        try:
            (choice,) = value["choices"]
            message, usage = choice["message"], value["usage"]
            calls = tuple(
                ToolCall(_text(item["id"]), _text(item["function"]["name"]), _text(item["function"]["arguments"]))
                for item in message.get("tool_calls") or ()
            )
            return Reply(
                replace(identity, served_name=_text(value["model"])), _text(choice["finish_reason"]),
                _text(message.get("content") or ""), calls,
                _count(usage["prompt_tokens"]), _count(usage["completion_tokens"]),
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ContractError("malformed_reply") from None


ADAPTERS = {
    # No request field for structured output, and no endpoint that counts tokens, was found.
    "mlx_lm": Adapter("mlx_lm", structured=False),
    "llama_cpp": Adapter(
        "llama_cpp", count_path="/v1/chat/completions/input_tokens", count_field="input_tokens",
        extra=(("prompt_hints", False),),
    ),
    # Endpoints that only claim compatibility differ, so nothing optional is assumed.
    "openai_compatible": Adapter("openai_compatible", structured=False),
    "vllm": Adapter(
        "vllm", limit_field="max_completion_tokens", count_path="/tokenize", count_field="count",
    ),
    "hosted": Adapter("hosted", limit_field="max_completion_tokens"),
}


class HttpProvider:
    """An adapter with a transport. The gateway refuses it: its boundary is not ``mock``."""

    boundary = "network"

    def __init__(
        self, identity: Identity, transport: Transport | None = None, counter: TokenCounter | None = None,
    ) -> None:
        self.identity = identity
        self.adapter = ADAPTERS[identity.backend]
        self.transport = transport or DisabledTransport()
        self.counter = counter
        self._identity = identity
        self._adapter = self.adapter
        self._route_transport = self.transport
        self._route_counter = self.counter

    def describe(self) -> Identity:
        if self.identity != self._identity or self.adapter != self._adapter:
            raise ContractError("identity_mismatch")
        return self._identity

    def _checked_call(self, call: Call) -> Identity:
        identity = self.describe()
        if call.served_name != identity.served_name:
            raise ContractError("identity_mismatch")
        return identity

    def count(self, call: Call, step: Callable[[], None] = lambda: None) -> int:
        identity, counter = self.describe(), self.counter
        self._transport()
        if self._adapter.count_path is None and counter is not self._route_counter:
            raise ContractError("tokenizer_mismatch")
        if self._adapter.count_path is not None or counter is None:
            self._checked_call(call)
            return self._adapter.counted(self._send(self._adapter.counting(call), step))
        # Another tokenizer or template gives another number, and the prompt could be cut unnoticed.
        pinned = (identity.tokenizer_digest, identity.template_digest)
        if None in pinned or (counter.tokenizer_digest, counter.template_digest) != pinned:
            raise ContractError("tokenizer_mismatch")
        self._checked_call(call)
        step()
        total = counter.count(call)
        step()
        self._transport()
        self.describe()
        if self.counter is not counter or (counter.tokenizer_digest, counter.template_digest) != pinned:
            raise ContractError("tokenizer_mismatch")
        return total

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        identity = self._checked_call(call)
        return self._adapter.reply(self._send(self._adapter.completion(call), step), identity)

    def _transport(self) -> Transport:
        if self.transport is not self._route_transport:
            raise ContractError("transport_mismatch")
        return self._route_transport

    def _send(self, request: HttpRequest, step: Callable[[], None]) -> bytes:
        identity = self.describe()
        response = self._transport().send(request, step)
        self._transport()
        self.describe()
        if response.destination != identity.destination:
            raise ContractError("unexpected_destination")
        if 300 <= response.status < 400:
            raise ContractError("redirect_refused")
        if response.status != 200:
            raise ContractError("provider_failed")
        return response.body


def _encode(body: dict[str, Any]) -> bytes:
    # A wire format with fractions, so not the canonical form used for records.
    return json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError
    return dict(pairs)


def _decode(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_REPLY_BYTES:
        raise ContractError("reply_too_large")
    try:
        value = json.loads(data.decode(), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ContractError("malformed_reply") from None
    if not isinstance(value, dict):
        raise ContractError("malformed_reply")
    return value


def _text(value: Any) -> str:
    if type(value) is not str:
        raise TypeError
    return value


def _count(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ContractError("malformed_reply")
    return value
