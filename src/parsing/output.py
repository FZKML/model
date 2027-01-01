"""Check a document against its source without trusting the parser that made it."""

import re
from typing import Any

from fzkml_common import ContractError, sha256, validate

from .limits import Meter
from .listing import read_listing
from .parsers import blocks, check_json, decode, lines_of

# A fixed list, so that the count does not depend on Python's Unicode version.
_HIDDEN = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164"
    "\ue000-\uf8ff\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e0fff\U000f0000-\U0010ffff]"
)
ARCHIVES = ("zip", "tar")


def document_schema(format: str) -> str:
    return f"parser/document-{'1.1.0' if format in ARCHIVES else '1.0.0'}.json"


def hidden_characters(text: str) -> int:
    return len(_HIDDEN.findall(text))


def check_document(
    document: Any, request: dict[str, Any], data: bytes, implementation: str, *, meter: Meter | None = None,
) -> None:
    """Refuse output that says anything the source does not.

    Text is derived again and must be equal. A listing is compared with a second reading of the archive that
    unpacks nothing. Where that is impossible, for example with compressed members, the document is refused.
    """
    limits = request["limits"]
    if meter is None:
        meter = Meter(limits["seconds"])
    meter.tick()
    archive = request["format"] in ARCHIVES
    if archive and isinstance(document, dict) and document.get("schema_version") == "1.0.0":
        # An older listing does not say where a member is, so there is nothing to follow.
        raise ContractError("listing_evidence_missing")
    validate(document, document_schema(request["format"]))
    wanted = {**request["parser"], "implementation": implementation}
    if (document["source"], document["format"], document["parser"]) != (
        request["source"], request["format"], wanted
    ) or document["source"]["digest"] != sha256(data):
        raise ContractError("unexpected_output", "source")
    segments, members = document["segments"], document["members"]
    meter.tick()
    if len(segments) > limits["segments"] or len(members) > limits["members"]:
        raise ContractError("output_too_large")
    if archive:
        if segments or document["hidden_characters"]:
            raise ContractError("unexpected_output", "segments")
        if members != read_listing(data, request["format"], limits, meter):
            raise ContractError("unexpected_output", "members")
        meter.tick()
        return
    if members:
        raise ContractError("unexpected_output", "members")
    text = decode(data)
    if request["format"] == "json":
        check_json(text, len(data), limits, meter)
    lines = lines_of(text)
    position = 0
    for item in segments:
        meter.tick()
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
    if request["format"] == "json":
        expected = [("data", 1, len(lines))]
    else:
        found = blocks(data, limits, meter, request["format"] == "markdown")
        expected = [(item["kind"], item["start_line"], item["end_line"]) for item in found["segments"]]
    if [(item["kind"], item["start_line"], item["end_line"]) for item in segments] != expected:
        raise ContractError("unexpected_output", "segments")
    if document["hidden_characters"] != hidden_characters(text):
        raise ContractError("unexpected_output", "hidden_characters")
    meter.tick()
