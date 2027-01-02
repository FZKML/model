"""Read a bounded recording of chat-completion server-sent events."""

from collections.abc import Callable, Iterator
from io import BytesIO
from typing import Any

from fzkml_common import ContractError

from .adapters import MAX_REPLY_BYTES, Adapter, _decode, _encode
from .provider import Identity, Reply

MAX_EVENTS = 4096
MAX_TOOLS = 64


def _events(body: bytes, step: Callable[[], None]) -> Iterator[bytes]:
    if len(body) > MAX_REPLY_BYTES:
        raise ContractError("reply_too_large")
    source = BytesIO(body)
    for count, line in enumerate(source, 1):
        step()
        if count > MAX_EVENTS:
            raise ContractError("reply_too_large")
        if line.startswith(b":") and line.endswith(b"\n"):
            continue
        if not line.startswith(b"data:") or not line.endswith(b"\n"):
            raise ContractError("malformed_reply")
        data = line[5:-1].removeprefix(b" ").removesuffix(b"\r")
        if source.readline() not in (b"\n", b"\r\n"):
            raise ContractError("malformed_reply")
        if data == b"[DONE]":
            if source.read(1):
                raise ContractError("malformed_reply")
            return
        yield data
    raise ContractError("malformed_reply")


def _tool_fragments(deltas: Any, pending: dict[int, dict[str, Any]]) -> None:
    if not isinstance(deltas, list):
        raise ContractError("malformed_reply")
    for fragment in deltas:
        if not isinstance(fragment, dict) or fragment.keys() - {"index", "id", "type", "function"}:
            raise ContractError("malformed_reply")
        index = fragment.get("index")
        if type(index) is not int or not 0 <= index < MAX_TOOLS:
            raise ContractError("malformed_reply")
        if fragment.get("type", "function") != "function":
            raise ContractError("malformed_reply")
        entry = pending.setdefault(index, {"id": [], "function": {"name": [], "arguments": []}})
        function = fragment.get("function", {})
        if not isinstance(function, dict) or function.keys() - entry["function"].keys():
            raise ContractError("malformed_reply")
        for field in ("name", "arguments"):
            if field in function:
                if not isinstance(function[field], str):
                    raise ContractError("malformed_reply")
                entry["function"][field].append(function[field])
        if "id" in fragment:
            if not isinstance(fragment["id"], str):
                raise ContractError("malformed_reply")
            entry["id"].append(fragment["id"])


def read_stream(adapter: Adapter, body: bytes, identity: Identity, step: Callable[[], None]) -> Reply:
    """Stage deltas privately. Only a terminated stream with usage can produce a reply."""
    text: list[str] = []
    pending: dict[int, dict[str, Any]] = {}
    finish = None
    usage = None
    for data in _events(body, step):
        event = _decode(data)
        if event.get("model") != identity.served_name:
            raise ContractError("identity_mismatch")
        choices = event.get("choices")
        if choices == [] and finish is not None and usage is None and isinstance(event.get("usage"), dict):
            usage = event["usage"]
            continue
        if finish is not None or event.get("usage") is not None or not isinstance(choices, list) or len(choices) != 1:
            raise ContractError("malformed_reply")
        choice = choices[0]
        if not isinstance(choice, dict) or type(choice.get("index")) is not int or choice["index"] != 0:
            raise ContractError("malformed_reply")
        delta = choice.get("delta")
        if not isinstance(delta, dict) or delta.keys() - {"role", "content", "tool_calls"}:
            raise ContractError("malformed_reply")
        if delta.get("role", "assistant") != "assistant":
            raise ContractError("malformed_reply")
        content = delta.get("content")
        if content is not None:
            if not isinstance(content, str):
                raise ContractError("malformed_reply")
            text.append(content)
        if "tool_calls" in delta:
            _tool_fragments(delta["tool_calls"], pending)
        finish = choice.get("finish_reason")
        if finish is not None and not isinstance(finish, str):
            raise ContractError("malformed_reply")
    if finish is None or usage is None or sorted(pending) != list(range(len(pending))):
        raise ContractError("malformed_reply")

    calls = [
        {"id": "".join(item["id"]), "function": {key: "".join(value) for key, value in item["function"].items()}}
        for _, item in sorted(pending.items())
    ]
    reply = {
        "model": identity.served_name, "usage": usage,
        "choices": [{"finish_reason": finish, "message": {"content": "".join(text), "tool_calls": calls}}],
    }
    try:
        return adapter.reply(_encode(reply), identity)
    except (ValueError, RecursionError):
        raise ContractError("malformed_reply") from None
