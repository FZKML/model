"""Check a document against its source without trusting the parser that made it."""

import re
from itertools import pairwise
from typing import Any

from fzkml_common import ContractError, sha256, validate
from source_identity.paths import check_members

from .parsers import decode, lines_of

# A fixed list, so that the count does not depend on Python's Unicode version.
_HIDDEN = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164"
    "\ue000-\uf8ff\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e0fff\U000f0000-\U0010ffff]"
)
_ARCHIVES = ("zip", "tar")


def hidden_characters(text: str) -> int:
    return len(_HIDDEN.findall(text))


def check_document(document: Any, request: dict[str, Any], data: bytes, implementation: str) -> None:
    """Refuse output that says anything the source does not."""
    validate(document, "parser/document-1.0.0.json")
    wanted = {**request["parser"], "implementation": implementation}
    if (document["source"], document["format"], document["parser"]) != (
        request["source"], request["format"], wanted
    ) or document["source"]["digest"] != sha256(data):
        raise ContractError("unexpected_output", "source")
    segments, members, limits = document["segments"], document["members"], request["limits"]
    if len(segments) > limits["segments"] or len(members) > limits["members"]:
        raise ContractError("output_too_large")
    if request["format"] in _ARCHIVES:
        if segments or document["hidden_characters"]:
            raise ContractError("unexpected_output", "segments")
        paths = [item["path"] for item in members]
        if any(left >= right for left, right in pairwise(paths)):
            raise ContractError("unexpected_output", "members")
        check_members(paths)
        if sum(item["size"] for item in members) > limits["expanded_bytes"]:
            raise ContractError("expansion_exceeded")
        return
    if members:
        raise ContractError("unexpected_output", "members")
    text = decode(data)
    lines = lines_of(text)
    position = 0
    for item in segments:
        start, end = item["start_line"] - 1, item["end_line"]
        if not position <= start < end <= len(lines) or item["text"] != "\n".join(lines[start:end]):
            raise ContractError("unexpected_output", "text")
        if len(item["text"].encode()) > limits["segment_bytes"]:
            raise ContractError("output_too_large")
        if any(line.strip() for line in lines[position:start]):
            raise ContractError("output_incomplete")
        position = end
    if any(line.strip() for line in lines[position:]):
        raise ContractError("output_incomplete")
    if document["hidden_characters"] != hidden_characters(text):
        raise ContractError("unexpected_output", "hidden_characters")
