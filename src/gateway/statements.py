"""Read a model's statements, and hold every quote against the passage it names (#158).

A quote that matches shows that the words stand there. It does not show that the statement follows from them.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError, loads, sha256, validate

SCHEMA = "inference/statements-1.0.0.json"
TYPED_SCHEMA = "inference/statements-1.1.0.json"
SHORTEST = 8
"""A shorter quote would match almost anywhere."""
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)*(?![\w])")
_NAME = re.compile(r"[A-Za-z_][\w]*(?:(?:::|\.|/|-)[\w]+)*")
CONFLICTS = frozenset({
    "claim_contradicted", "conflicting_evidence", "contradicted", "contradiction_recorded", "contradicts",
    "pins_disagree",
})
STALE = frozenset({
    "dependency_not_live", "evidence_expired", "evidence_withdrawn", "gone", "obligation_stale", "place_changed",
    "stale", "stale_dependency", "superseded",
})


@dataclass(frozen=True)
class Passage:
    """One whole citation from the evidence, under the name the model knows it by."""

    id: str
    citation: Mapping[str, Any]
    source: str
    roles: tuple[str, ...]
    text: str = field(repr=False)
    states: tuple[str, ...] = ()
    """What the evidence says about this place, such as ``stale``. Part of the prompt and of what is shown."""

    def shown(self) -> str:
        """One line of ASCII JSON. The text cannot end its string, and hidden characters are escapes."""
        cited = self.citation
        return json.dumps({
            "passage": self.id, "repository": cited["repository"], "commit": cited["commit"], "path": cited["path"],
            "lines": cited["span"], "symbol": cited["symbol"], "roles": self.roles, "states": self.states, "text": self.text,
        }, ensure_ascii=True)


@dataclass(frozen=True)
class Quote:
    passage: Passage
    text: str = field(repr=False)
    lines: tuple[int, int]
    """The lines of the file in which the quote stands. The first place, if there are several."""

    def digest(self) -> dict[str, Any]:
        cited = self.passage.citation
        return {
            "source": self.passage.source, "lines": cited["lines"], "span": list(self.lines),
            "quote": sha256(self.text.encode()),
        }


@dataclass(frozen=True)
class Statement:
    text: str = field(repr=False)
    quotes: tuple[Quote, ...]
    claim: Mapping[str, Any] | None = field(default=None, repr=False)
    wire_version: str = "1.0.0"

    @property
    def quoted_support(self) -> str:
        return "quotation" if any(self.text == quote.text for quote in self.quotes) else "unverified_interpretation"


def read_statements(text: str, passages: Sequence[Passage]) -> tuple[Statement, ...]:
    """Every statement with checked quotes, or ContractError. One bad quote spoils the whole answer."""
    try:
        value = loads(text.encode())
        schema = TYPED_SCHEMA if isinstance(value, dict) and value.get("schema_version") == "1.1.0" else SCHEMA
        validate(value, schema)
    except (ContractError, UnicodeEncodeError):
        # Nothing is repaired, and the reason does not repeat the text.
        raise ContractError("invalid_statements") from None
    if value["insufficient"]:
        raise ContractError("model_abstained")
    known = {item.id: item for item in passages}
    found = []
    for item in value["statements"]:
        quotes = []
        for cited in item["quotes"]:
            if cited["passage"] not in known:
                raise ContractError("unknown_passage")
            quotes.append(locate(known[cited["passage"]], cited["text"]))
        prose = item.get("text", "")
        if "text" in item:
            _within(prose, quotes)
        found.append(Statement(prose, tuple(quotes), item.get("claim"), value["schema_version"]))
    return tuple(found)


def locate(passage: Passage, text: str) -> Quote:
    """Exactly these characters, in this passage. Case and spaces count."""
    if len(text.strip()) < min(SHORTEST, len(passage.text.strip())):
        raise ContractError("quote_too_short")
    at = passage.text.find(text)
    if at < 0:
        raise ContractError("quote_mismatch")
    first = passage.citation["span"][0] + passage.text.count("\n", 0, at)
    return Quote(passage, text, (first, first + text.count("\n")))


def _within(statement: str, quotes: Sequence[Quote]) -> None:
    """Numbers and code names in a statement must stand in its own quotes or in where they come from.

    This catches an invented number or symbol. It understands nothing, so it cannot confirm a statement.
    """
    held = " ".join(
        f"{quote.text} {quote.passage.citation['path']} {quote.passage.citation['symbol']} "
        f"{quote.passage.citation['repository']} {quote.lines[0]} {quote.lines[1]}" for quote in quotes
    )
    numbers, names = set(_NUMBER.findall(held)), set(_words(held))
    if not set(_NUMBER.findall(statement)) <= numbers:
        raise ContractError("statement_beyond_quote")
    for name in _NAME.findall(statement):
        # Only what is written like code. Whether prose is right cannot be seen here.
        if ("_" in name or "::" in name) and name not in names:
            raise ContractError("statement_beyond_quote")


def _words(text: str) -> list[str]:
    whole = _NAME.findall(text)
    return [*whole, *(part for item in whole for part in re.split(r"::|\.|/|-", item))]
