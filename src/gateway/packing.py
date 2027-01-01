"""Select whole, scoped passages before applying either context budget."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError
from trust_boundary.labels import Label

from .messages import Message
from .statements import Passage

LIMIT = 64
_ORDER = (
    "definition", "candidate", "claim", "rule", "before", "after", "specification", "rule_place",
    "evidence", "counter_evidence", "test", "caller", "dependency", "document",
)
_REQUIRED = {"definition", "claim", "rule", "before", "after", "rule_place", "evidence", "counter_evidence"}
_INCOMPLETE = {"items_left_out", "findings_left_out", "limitations_left_out", "nothing_to_cite"}


@dataclass(frozen=True)
class EvidencePlan:
    passages: tuple[Passage, ...]
    required: frozenset[str]
    qualifiers: dict[str, tuple[str, ...]]
    absence: frozenset[tuple[str, str]]
    incomplete: bool


def _changes(items: Sequence[dict[str, Any]], pins: dict[str, tuple[str | None, str]]) -> tuple[set[tuple[str, str]], bool]:
    sides = {"before": {}, "after": {}}
    for item in items:
        role = item["role"]
        if role not in sides:
            continue
        cited, subject = item["citation"], item["subject"]
        repo, commit = cited["repository"], cited["commit"]
        pair = pins.get(repo)
        if pair is None or pair[0 if role == "before" else 1] != commit:
            return set(), True
        key = repo, subject, item["about"] or subject, item["status"]
        sides[role][key] = item["about"]

    absent: set[tuple[str, str]] = set()
    for role, other, one_sided, counterpart in (("before", "after", "deleted", 1), ("after", "before", "added", 0)):
        for (repo, subject, about, state), linked in sides[role].items():
            opposite = pins[repo][counterpart]
            if linked is None and state == one_sided and opposite is not None:
                # The index may label a file added/deleted when only one side was readable.
                absent.add((repo, opposite))
            elif (repo, about, subject, state) not in sides[other]:
                return set(), True
    return absent, False


def plan(payload: dict[str, Any], query: dict[str, Any] | None, text: Callable[[dict[str, Any]], str]) -> EvidencePlan:
    """Determine all mandatory citations before reading, coalescing or trimming passages."""
    items = payload["items"]
    pins = {row["id"]: (row["base"], row["commit"]) for row in query["repositories"]} if query is not None else {}
    absence, missing_side = _changes(items, pins)
    incomplete = missing_side or any(row["code"] in _INCOMPLETE for row in payload["findings"])
    claim_subjects = {(item["citation"]["repository"], item["citation"]["commit"], item["subject"])
                      for item in items if item["role"] == "claim"}
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}

    def rank(item: dict[str, Any]) -> tuple[Any, ...]:
        cited = item["citation"]
        return (_ORDER.index(item["role"]), item["about"] or "", item["subject"], cited["repository"],
                cited["commit"], cited["path"], tuple(cited["span"]), tuple(item["notes"]), item["status"],
                cited["tree"], cited["blob"], cited["lines"], cited["symbol"], item["source"])

    for item in sorted(items, key=rank):
        cited = item["citation"]
        key = (cited["repository"], cited["commit"], cited["tree"], cited["path"], cited["blob"], tuple(cited["span"]),
               cited["lines"], cited["symbol"], item["source"])
        groups.setdefault(key, []).append(item)

    result, required, qualifiers = [], set(), {}
    for group in groups.values():
        first = group[0]
        cited = first["citation"]
        roles = tuple(dict.fromkeys(item["role"] for item in group))
        mandatory = bool(_REQUIRED.intersection(roles)) or any(
            item["role"] == "dependency" and (cited["repository"], cited["commit"], item["about"]) in claim_subjects
            for item in group
        )
        body = text(cited)
        if not body.strip():
            incomplete |= mandatory
            continue
        name = f"p{len(result) + 1}"
        states = tuple(dict.fromkeys(item["status"] for item in group if item["status"]))
        result.append(Passage(name, cited, first["source"], roles, body, states))
        if mandatory:
            required.add(name)
            notes = tuple(sorted({note for item in group for note in item["notes"]}))
            if notes:
                qualifiers[name] = notes
    return EvidencePlan(tuple(result), frozenset(required), qualifiers, frozenset(absence), incomplete)


def select(
    evidence: EvidencePlan, head: tuple[Message, ...], counter: Callable[[Sequence[Message]], int], room: int, label: Label,
) -> tuple[tuple[Message, ...], tuple[Passage, ...], int]:
    """Keep every required member, then fill in order using exact counts of whole prompts."""
    passages = evidence.passages
    if evidence.incomplete:
        raise ContractError("evidence_incomplete")
    if not passages:
        raise ContractError("nothing_to_quote")
    required = evidence.required or frozenset({passages[0].id})
    if len(required) > LIMIT:
        raise ContractError("evidence_too_large")
    messages: dict[int, Message] = {}
    selected = {i for i, item in enumerate(passages) if item.id in required}

    def message(i: int) -> Message:
        if i not in messages:
            item = passages[i]
            content = item.shown()
            if notes := evidence.qualifiers.get(item.id):
                content = json.dumps({**json.loads(content), "qualifiers": notes}, ensure_ascii=True)
            messages[i] = Message("user", content, label, item.source)
        return messages[i]

    def prompt(indices: set[int]) -> tuple[Message, ...]:
        return (*head, *(message(i) for i in sorted(indices)))

    optional = [i for i in range(len(passages)) if i not in selected]
    preferred = selected.union(optional[: LIMIT - len(selected)])
    first = prompt(preferred)
    total = counter(first)
    if total <= room:
        return first, tuple(passages[i] for i in sorted(preferred)), total
    if preferred == selected:
        raise ContractError("evidence_too_large")
    chosen = prompt(selected)
    tokens = counter(chosen)
    if tokens > room:
        raise ContractError("evidence_too_large")
    for i in optional:
        if len(selected) == LIMIT:
            break
        candidate = prompt(selected | {i})
        counted = counter(candidate)
        if counted <= room:
            selected.add(i)
            chosen, tokens = candidate, counted
    return chosen, tuple(passages[i] for i in sorted(selected)), tokens
