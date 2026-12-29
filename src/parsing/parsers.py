"""The pinned parsers. Each takes bytes and limits and returns segments or members.

They refuse what two readers could understand differently instead of repairing it. Standard
library only. Their output is checked again by ``output.check_document``.
"""

import json
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, sha256

from .archives import list_tar, list_zip
from .limits import Meter

Parts = dict[str, list[dict[str, Any]]]
Parse = Callable[[bytes, dict[str, int], Meter], Parts]

_HEADING = re.compile(r" {0,3}#{1,6}([ \t]|\Z)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_JSON_STRUCTURE = re.compile(r'\\.|["{}\[\]]', re.DOTALL)
JSON_MAX_DEPTH = 128


def decode(data: bytes) -> str:
    """UTF-8 without a byte order mark or control characters, or nothing."""
    if data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        raise ContractError("ambiguous_encoding")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ContractError("ambiguous_encoding") from None
    # A lone carriage return is a line break for some readers and not for others.
    if any(unicodedata.category(character) == "Cc" and character not in "\t\n" for character in
           text.replace("\r\n", "\n")):
        raise ContractError("ambiguous_encoding", "control character")
    return text


def lines_of(text: str) -> list[str]:
    """Lines as an editor numbers them. Only a line feed ends a line."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _segment(kind: str, lines: list[str], start: int, end: int) -> dict[str, Any]:
    return {"kind": kind, "start_line": start + 1, "end_line": end, "text": "\n".join(lines[start:end])}


def blocks(data: bytes, limits: dict[str, int], meter: Meter, markdown: bool) -> Parts:
    lines = lines_of(decode(data))
    segments: list[dict[str, Any]] = []
    start: int | None = None
    position = 0

    def close(end: int) -> None:
        nonlocal start
        if start is not None:
            segments.append(_segment("paragraph", lines, start, end))
            start = None

    while position < len(lines):
        meter.tick()
        line = lines[position]
        fence = _FENCE.match(line) if markdown else None
        if fence:
            close(position)
            mark = fence.group(1)
            closing = re.compile(rf" {{0,3}}{re.escape(mark[0])}{{{len(mark)},}}[ \t\r]*\Z")
            end = position + 1
            while end < len(lines) and not closing.match(lines[end]):
                meter.tick()
                end += 1
            if end == len(lines):
                raise ContractError("malformed_document", "open code block")
            segments.append(_segment("code", lines, position, end + 1))
            position = end
        elif markdown and _HEADING.match(line):
            close(position)
            segments.append(_segment("heading", lines, position, position + 1))
        elif not line.strip():
            close(position)
        elif start is None:
            start = position
        position += 1
        if len(segments) > limits["segments"]:
            raise ContractError("output_too_large")
    close(len(lines))
    return {"segments": segments, "members": []}


def parse_text(data: bytes, limits: dict[str, int], meter: Meter) -> Parts:
    return blocks(data, limits, meter, markdown=False)


def parse_markdown(data: bytes, limits: dict[str, int], meter: Meter) -> Parts:
    return blocks(data, limits, meter, markdown=True)


def _unique(pairs: list[tuple[str, Any]]) -> None:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ContractError("malformed_document", "duplicate key")


def _refuse(_: str) -> None:
    raise ContractError("malformed_document", "not a number")


def check_json(text: str, data_bytes: int, limits: dict[str, int], meter: Meter) -> None:
    """Verify one bounded JSON value, including any result returned by a worker."""
    depth, quoted = 0, False
    for token in _JSON_STRUCTURE.finditer(text):
        meter.tick()
        value = token[0]
        if value == '"':
            quoted = not quoted
        elif not quoted:
            if value in ("[", "{"):
                depth += 1
                if depth > JSON_MAX_DEPTH:
                    raise ContractError("too_deep")
            elif value in ("]", "}"):
                depth -= 1
                if depth < 0:
                    raise ContractError("malformed_document")
    segment_bytes = data_bytes - 1 if text.endswith("\n") else data_bytes
    if segment_bytes > limits["segment_bytes"]:
        raise ContractError("output_too_large")
    meter.tick()
    try:
        json.loads(text, object_pairs_hook=_unique, parse_constant=_refuse, parse_int=str, parse_float=str)
    except RecursionError:
        raise ContractError("too_deep") from None
    except ContractError:
        raise
    except ValueError:
        raise ContractError("malformed_document") from None
    meter.tick()


def parse_json(data: bytes, limits: dict[str, int], meter: Meter) -> Parts:
    """Check that the text is one unambiguous JSON value, and keep it as it is written."""
    text = decode(data)
    check_json(text, len(data), limits, meter)
    lines = lines_of(text)
    return {"segments": [_segment("data", lines, 0, len(lines))], "members": []}


PARSERS: dict[tuple[str, str], tuple[tuple[str, ...], Parse]] = {
    ("text", "1.0.0"): (("text",), parse_text),
    ("markdown", "1.0.0"): (("markdown",), parse_markdown),
    ("json", "1.0.0"): (("json",), parse_json),
    ("zip_listing", "2.0.0"): (("zip",), list_zip),
    ("tar_listing", "2.0.0"): (("tar",), list_tar),
}
"""Exact name and version, and the formats each may read. A behaviour change needs a new version."""

IMPLEMENTATION = sha256(b"".join(
    (Path(__file__).parent / name).read_bytes() for name in ("archives.py", "limits.py", "parsers.py")
))
"""Digest of the code that parses, recorded with every result."""
