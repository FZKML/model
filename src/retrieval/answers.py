"""Check a drafted answer against the passages it cites. The draft is untrusted, whoever wrote it."""

import re
from typing import Any

from fzkml_common import Record, reference, seal, sha256, validate, verify

from .rank import names

_NUMBER = re.compile(r"(?<![\w.])-?\d[\d_,]*(?:\.\d+)?%?")
_STRONG = re.compile(
    r"\b(verified|proven|proved|proves|guarantee[ds]?|certified|secure|private|safe|correct)\b", re.I
)
_LEAST_QUOTE = 12
"""Characters. A shorter quote, such as one common word, points at nothing."""


def _plain(text: str) -> str:
    return " ".join(text.split())


def _numbers(text: str) -> set[str]:
    return {item.replace(",", "").replace("_", "").rstrip("%") for item in _NUMBER.findall(text)}


def _faults(statement: dict[str, Any], passages: list[dict[str, Any]]) -> list[str]:
    found, sources = set[str](), []
    if not statement["citations"]:
        return ["uncited"]
    for item in statement["citations"]:
        if item["passage"] >= len(passages):
            found.add("unknown_passage")
            continue
        passage = passages[item["passage"]]
        # Line breaks may differ in a quote. Nothing else may.
        if len(_plain(item["quote"])) < _LEAST_QUOTE:
            found.add("quote_too_short")
        elif _plain(item["quote"]) not in _plain(passage["text"]):
            found.add("quote_not_found")
        sources.append(passage)
    if not sources:
        return sorted(found)
    text = "\n".join(
        " ".join((p["text"], p["citation"]["path"], p["citation"]["symbol"])) for p in sources
    )
    # A name or number that no cited passage contains came from somewhere else.
    if any(name.replace("::", ".") not in text.replace("::", ".") for name in names(statement["text"])):
        found.add("name_not_in_source")
    if not _numbers(statement["text"]) <= _numbers(text):
        found.add("number_not_in_source")
    said = {word.lower() for word in _STRONG.findall(statement["text"])}
    if (statement["claims"] == "verified" or not said <= {w.lower() for w in _STRONG.findall(text)}) and all(
        p["evidence_class"] != "claim" or not p["limitations"][0].startswith("Claim graph: PASS")
        for p in sources
    ):
        # Reading code, a test or a document shows what they say. Only an accepted claim says more.
        found.add("stronger_than_source")
    return sorted(found)


def check_answer(pack: Record, draft: dict[str, Any], *, actor: dict[str, str], now: str) -> Record:
    """Seal what is wrong with each statement.

    No fault means that quotes, names and numbers are in the cited text. It does not mean that the
    statement follows from it, so the outcome is always NO_DECISION.
    """
    verify(pack)
    validate(draft, "context/draft-1.0.0.json")
    passages = pack["payload"]["passages"]
    rows = [
        {
            "statement": sha256(item["text"].encode()),
            "passages": sorted({c["passage"] for c in item["citations"]}),
            "faults": _faults(item, passages),
        }
        for item in draft["statements"]
    ]
    used = {number for row in rows for number in row["passages"] if number < len(passages)}
    faults = {fault for row in rows for fault in row["faults"]}
    return seal(
        kind="context.answer_check",
        subject_id=f"context:answer:{pack['envelope']['digest'][7:39]}",
        payload={
            "schema_version": "1.0.0",
            "statements": rows,
            "limitations": sorted({text for n in used for text in passages[n]["limitations"]}),
            "usable": bool(rows) and not faults,
        },
        purpose="evidence",
        actor=actor,
        policy_epoch=pack["envelope"]["policy_epoch"],
        created_at=now,
        inputs=[reference("pack", pack)],
        outcome="NO_DECISION",
        reasons=sorted(faults) if faults else ["meaning_not_checked"],
        invalidated_by=["draft_changed", *pack["envelope"]["decision"]["invalidated_by"]],
    )
