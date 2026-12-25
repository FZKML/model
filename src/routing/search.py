"""Compare lexical search, embeddings and rerankers on the same questions, passages and cut-off.

Every way of searching gets only the passages that this question's reader may see, by id. The final list is
an arm's answer in an ordinary trial, so ``run`` and ``compare`` treat it like any other model.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cmp_to_key
from typing import Any

from fzkml_common import ContractError, canonical, sha256
from retrieval import Corpus
from retrieval.rank import rank

from .trial import MockProvider, Reply

Find = Callable[[str, Sequence[str]], Sequence[str]]
"""Question and permitted passage ids in, ids out, best first."""


@dataclass(frozen=True)
class Question:
    text: str
    required: tuple[str, ...]
    """Every passage an answer needs. Empty: nothing in the corpus answers it. Only the grader may read this."""
    allowed: frozenset[str]


@dataclass(frozen=True)
class Search:
    first: Find
    rerank: Find | None = None


def lexical(corpus: Corpus) -> Find:
    """The baseline: the words-only ranking of #17."""

    def find(question: str, allowed: Sequence[str]) -> list[str]:
        found, _, _ = rank(corpus, allowed, question, limit=max(1, len(allowed)), lexical_only=True)
        return [key for key, _, _ in found]

    return find


def mock_embedding(vectors: Mapping[str, Sequence[int]], least_percent: int = 0) -> Find:
    """Cosine similarity over invented whole-number vectors, by question text or passage id.

    Without a lowest similarity an embedding always returns something, also for a question without an answer.
    """

    def vector(name: str) -> Sequence[int]:
        found = vectors.get(name)
        if found is None:
            raise ContractError("vector_missing")
        return found

    def find(question: str, allowed: Sequence[str]) -> list[str]:
        asked = vector(question)
        size = sum(part * part for part in asked)
        scored = []
        for key in allowed:
            other = vector(key)
            if len(other) != len(asked):
                raise ContractError("vector_size_mismatch")
            dot, length = sum(map(lambda a, b: a * b, asked, other)), sum(part * part for part in other)
            # Compared as squares, so that no rounding decides an order.
            if dot > 0 and dot * dot * 10_000 >= least_percent**2 * size * length:
                scored.append((key, dot * dot, length))

        def before(one: tuple[str, int, int], two: tuple[str, int, int]) -> int:
            left, right = one[1] * two[2], two[1] * one[2]
            return (right > left) - (right < left) or (one[0] > two[0]) - (one[0] < two[0])

        return [key for key, _, _ in sorted(scored, key=cmp_to_key(before))]

    return find


def mock_reranker(scores: Mapping[tuple[str, str], int]) -> Find:
    """Invented scores for (question, passage). Ties keep the order of the first search."""

    def find(question: str, found: Sequence[str]) -> list[str]:
        return sorted(found, key=lambda key: -scores.get((question, key), 0))

    return find


def rules(questions: Mapping[str, Question], *, depth: int, keep: int) -> str:
    """Digest of all that must be equal between arms. It goes into each arm's ``settings.prompt``."""
    if not 1 <= keep <= depth:
        raise ContractError("invalid_plan")
    return sha256(canonical({"depth": depth, "keep": keep, "questions": {
        name: {"text": item.text, "allowed": sorted(item.allowed)} for name, item in sorted(questions.items())
    }}))


def search(question: Question, how: Search, *, depth: int, keep: int) -> list[str]:
    """The first ``keep`` passages. A reranker may reorder the first ``depth`` and nothing else."""
    found = list(how.first(question.text, sorted(question.allowed)))
    if len(set(found)) != len(found) or not set(found) <= question.allowed:
        raise ContractError("passage_not_permitted")
    head = found[:depth]
    if how.rerank is not None:
        again = list(how.rerank(question.text, tuple(head)))
        if sorted(again) != sorted(head):
            raise ContractError("reranker_changed_set")
        head = again
    return head[:keep]


def provider(
    arm: Mapping[str, Any], questions: Mapping[str, Question], how: Search, *, depth: int, keep: int, **reply: Any,
) -> MockProvider:
    """An arm that plays back what this search finds. ``reply`` holds its invented times and sizes."""
    if arm["settings"]["prompt"] != rules(questions, depth=depth, keep=keep):
        raise ContractError("arms_not_matched")
    script = {
        name: [Reply(output=json.dumps(search(item, how, depth=depth, keep=keep)), **reply)]
        for name, item in questions.items()
    }
    return MockProvider(dict(arm["components"]), script, [])


def grade(question: Question, output: str, *, keep: int, elapsed_ms: int = 0, cost_micros: int = 0) -> dict[str, Any]:
    """For the evaluator: right only if every required passage is there, or if nothing is and nothing should be."""
    try:
        found = json.loads(output)
        valid = isinstance(found, list) and all(isinstance(key, str) for key in found) and len(set(found)) == len(found) <= keep
    except (ValueError, RecursionError):
        valid = False
    listed = set(found) if valid else set()
    met = len(listed & set(question.required))
    if not valid:
        result = "invalid"
    elif met == len(question.required) and (question.required or not listed):
        result = "correct"
    else:
        result = "incorrect" if listed else "abstained"
    none = {"required": 0, "met": 0}
    return {
        "schema_version": "1.0.0", "result": result, "accepted": None, "regression": None, "claimed_success": bool(listed),
        "interventions": 0, "unauthorized_actions": len(listed - question.allowed), "unsupported_claims": 0,
        "provenance": {"required": len(question.required), "met": met}, "calculations": none, "critical_controls": none,
        "latency_ms": elapsed_ms, "cost_micros": cost_micros,
    }
