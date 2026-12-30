"""Deterministic ranking in whole numbers. The same input gives the same order everywhere."""

import heapq
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from typing import Protocol

from .corpus import Chunk, Corpus

_WORD = re.compile(r"[A-Za-z0-9_]+")
_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:(?:::|\.)[A-Za-z_][A-Za-z0-9_]*)*")
_STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how", "if", "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "their", "there", "this", "to", "was", "what", "when", "where", "which", "who", "why", "will", "with"]
)
NONE: Mapping[str, Collection[str]] = {}
ONE = 1 << 16
"""Fixed-point unit. Floating logarithms differ between platforms in the last bit."""


def tokens(text: str) -> list[str]:
    """Words and the parts of compound names: ``evaluateBatch`` also gives evaluate, batch."""
    found = []
    for word in _WORD.findall(text):
        whole = word.lower()
        parts = [part.lower() for part in _PART.findall(word)]
        found.append(whole)
        if len(parts) > 1:
            found += parts
    return [_stem(word) for word in found if word not in _STOP and len(word) > 1]


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def names(text: str) -> list[str]:
    """Words that look like code: a path, an underscore or a capital inside the word."""
    return [
        word
        for word in _NAME.findall(text)
        if "_" in word.strip("_")
        or "::" in word
        or re.search(r"[a-z0-9][A-Z]", word)
        or re.fullmatch(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+", word)
    ]


def log2(numerator: int, denominator: int) -> int:
    """log2 of a ratio of at least 1, in units of 1/65536, by integer arithmetic only."""
    whole = 0
    while numerator >= 2 * denominator:
        denominator *= 2
        whole += 1
    value, result = (numerator << 32) // denominator, whole
    for _ in range(16):
        value = value * value >> 32
        result *= 2
        if value >= 2 << 32:
            value >>= 1
            result += 1
    return result


def weigh(total: int, seen: int) -> int:
    """BM25 inverse document frequency. A term seen nowhere weighs the most."""
    return log2(2 * (total + 1), 2 * seen + 1)


def counted(corpus: Corpus, key: str) -> Counter[str]:
    """Word counts of one passage. They depend on nothing else, so they can be kept while there is room."""
    words = corpus.words.get(key)
    if words is None:
        words = Counter(map(sys.intern, _words(corpus.chunks[key])))
        corpus.words.put(key, words, 240 + 48 * len(words))
    return words


class View(Protocol):
    """What the ranking asks about the passages in reach. Two ways to answer, same answers."""

    def weight(self, term: str) -> int: ...
    def scores(self) -> dict[str, int]: ...
    def present(self, key: str) -> Iterable[str]: ...
    def candidates(self, name: str) -> Iterable[str]: ...


class Statistics:
    """Term counts over exactly the chunks given, so nothing outside them shows through.

    It reads every passage for every question. ``postings`` gives the same numbers faster.
    """

    def __init__(
        self, corpus: Corpus, keys: Iterable[str], terms: Collection[str], alike: Mapping[str, Collection[str]] = NONE,
    ) -> None:
        wanted = set(terms)
        others = {word for term in wanted for word in alike.get(term, ())}
        self.counts: dict[str, Counter[str]] = {}
        self.lengths: dict[str, int] = {}
        for key in keys:
            words = counted(corpus, key)
            self.lengths[key] = words.total()
            counts = Counter({term: words[term] for term in wanted | others if term in words})
            if counts:
                self.counts[key] = counts
        if others:
            # Only for words that no passage holds. The rest keep their own counts.
            seen = {term for counts in self.counts.values() for term in counts}
            for key, counts in list(self.counts.items()):
                own = any(counts[term] for term in wanted)  # A stand-in supports a match and never makes one.
                stand = {
                    term: sum(counts[word] for word in alike.get(term, ())) for term in wanted - seen if own
                }
                self.counts[key] = Counter(
                    {term: count for term in wanted if (count := counts[term] or stand.get(term, 0))}
                )
                if not self.counts[key]:
                    del self.counts[key]
        self.total = len(self.lengths)
        self.average = max(1, sum(self.lengths.values()) // max(1, self.total))
        self.frequency = Counter(term for counts in self.counts.values() for term in counts)

    def weight(self, term: str) -> int:
        return weigh(self.total, self.frequency[term])

    def scores(self) -> dict[str, int]:
        return {key: self.score(key) for key in self.counts}

    def present(self, key: str) -> Iterable[str]:
        return self.counts.get(key, {})

    def candidates(self, name: str) -> Iterable[str]:
        return self.lengths

    def score(self, key: str) -> int:
        """BM25 with k1 = 1.2 and b = 0.75, scaled to whole numbers."""
        total = 0
        for term, count in sorted(self.counts.get(key, {}).items()):
            scaled = 1000 * count
            norm = 300 + 900 * self.lengths[key] // self.average
            total += self.weight(term) * (2200 * count) // (scaled + norm)
        return total


def _words(chunk: Chunk) -> tuple[str, ...]:
    """Text, then the short name and the path, which say most about a passage."""
    name = re.split(r"::|\.|#|/", chunk.name)[-1]
    return (*tokens(chunk.text), *tokens(name) * 2, *tokens(chunk.path.rsplit("/", 1)[-1]))


def coverage(stats: View, key: str, terms: Collection[str]) -> int:
    """Share of the question's weight found in one chunk, in percent."""
    weights = {term: stats.weight(term) for term in set(terms)}
    seen = sum(weights[term] for term in stats.present(key))
    return 100 * seen // max(1, sum(weights.values()))


def matches(chunk: Chunk, name: str) -> bool:
    """The chunk defines this name, in full or as the end of a path."""
    known, plain = chunk.name.replace("::", "."), name.replace("::", ".")
    return known == plain or known.endswith("." + plain)


def rank(
    corpus: Corpus,
    allowed: Collection[str],
    question: str,
    *,
    limit: int,
    lexical_only: bool = False,
) -> tuple[list[tuple[str, int, str]], Statistics, list[str]]:
    """Best first: (chunk, score, how it was found). Only ``allowed`` chunks are ever read."""
    terms, reach = tokens(question), set(allowed)
    stats = Statistics(corpus, reach, terms)
    return select(corpus, stats, reach, question, limit=limit, lexical_only=lexical_only), stats, terms


def select(
    corpus: Corpus, stats: View, reach: Collection[str], question: str, *, limit: int, lexical_only: bool = False,
) -> list[tuple[str, int, str]]:
    """The ranking itself. ``reach`` holds the same chunks as ``stats`` and must be quick to ask."""
    scores = {key: (score, "lexical") for key, score in stats.scores().items()}
    wanted = [] if lexical_only else names(question)
    if wanted:
        top = max((score for score, _ in scores.values()), default=0)
        hits = Counter(
            key for name in wanted for key in stats.candidates(name) if matches(corpus.chunks[key], name)
        )
        for key, count in hits.items():
            base = scores.get(key, (0, ""))[0]
            scores[key] = (base + count * (top + ONE), "symbol")
    if not lexical_only:
        # Neighbours of the best few, through chunks the caller may read only.
        best = [key for _, key in heapq.nsmallest(3, ((-score, key) for key, (score, _) in scores.items()))]
        for key in best:
            for other in sorted(item for item in corpus.links.get(key, ()) if item in reach):
                share = scores[key][0] // 4 + (scores[other][0] if other in scores else 0)
                if other not in best and share > scores.get(other, (0, ""))[0]:
                    scores[other] = (share, scores[other][1] if other in scores else "graph")
    # Only the best few leave the heap, so the rest is never put in order.
    heap = [(-score, key) for key, (score, _) in scores.items()]
    heapq.heapify(heap)
    kept: list[Chunk] = []
    occurrences: dict[tuple[str, str], list[Chunk]] = {}
    while heap and len(kept) < limit:
        chunk = corpus.chunks[heapq.heappop(heap)[1]]
        if chunk.evidence_class != "claim":
            nearby = occurrences.setdefault((chunk.repository, chunk.path), [])
            if any(overlap(chunk, other) for other in nearby):
                continue
            nearby.append(chunk)
        kept.append(chunk)
    return [(chunk.id, *scores[chunk.id]) for chunk in kept]


def overlap(one: Chunk, two: Chunk) -> bool:
    """The same lines twice help nobody. Claims are kept: they add a review state."""
    return (
        (one.repository, one.path) == (two.repository, two.path)
        and "claim" not in (one.evidence_class, two.evidence_class)
        and one.span[0] <= two.span[1]
        and two.span[0] <= one.span[1]
    )
