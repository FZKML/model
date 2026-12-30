"""Bounded, request-local immutable citation facts. No authorization decisions are cached."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError, sha256
from repo_index.source import object_id
from repo_index.text import split_lines

MAX_BYTES = 2 << 20
MAX_BLOBS = 8
MAX_SPANS = 128
_ENTRY_BYTES = 256


@dataclass
class Blob:
    body: bytes
    lines: list[str]
    spans: dict[tuple[int, int, str], str] = field(default_factory=dict)


@dataclass
class ContextFacts:
    scope: tuple[Any, ...]
    blobs: dict[tuple[str, ...], Blob] = field(default_factory=dict)
    size: int = 0
    spans: int = 0
    hits: int = 0
    misses: int = 0

    def resolve(self, lookup: Callable[[dict[str, Any]], bytes]) -> Callable[[dict[str, Any]], str]:
        """Reopen each blob at every boundary before reusing a fact about its verified bytes."""
        checked: dict[tuple[str, ...], Blob] = {}

        def locate(cited: dict[str, Any]) -> str:
            key = cited["repository"], cited["commit"], cited["tree"], cited["blob"]
            blob = checked.get(key)
            if blob is None:
                body = lookup(cited)
                previous = self.blobs.get(key)
                if previous is not None and body == previous.body:
                    blob = previous
                else:
                    if object_id("blob", body) != cited["blob"]:
                        raise ContractError("citation_mismatch")
                    blob = Blob(body, split_lines(body.decode("utf-8", "replace")))
                if blob is previous or self._remember(key, blob):
                    checked[key] = blob
            start, end = cited["span"]
            span = start, end, cited["lines"]
            if span in blob.spans:
                self.hits += 1
                return blob.spans[span]
            self.misses += 1
            text = verified_text(blob.lines, cited)
            size = _ENTRY_BYTES + 4 * len(text)
            if checked.get(key) is blob and self.spans < MAX_SPANS and self.size + size <= MAX_BYTES:
                blob.spans[span] = text
                self.size += size
                self.spans += 1
            return text

        return locate

    def _remember(self, key: tuple[str, ...], blob: Blob) -> bool:
        # Count decoded text, list slots and object overhead as well as the raw bytes.
        used = self.size + _ENTRY_BYTES + len(blob.body) + 80 * len(blob.lines)
        if key in self.blobs or len(self.blobs) >= MAX_BLOBS or used > MAX_BYTES:
            return False
        used += 4 * sum(map(len, blob.lines))
        if used > MAX_BYTES:
            return False
        self.blobs[key] = blob
        self.size = used
        return True


def verified_text(lines: list[str], cited: dict[str, Any]) -> str:
    first, last = cited["span"]
    if not 1 <= first <= last <= len(lines):
        raise ContractError("citation_mismatch")
    text = "\n".join(lines[first - 1:last])
    if sha256(text.encode()) != cited["lines"]:
        raise ContractError("citation_mismatch")
    return text
