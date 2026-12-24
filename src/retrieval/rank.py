"""Deterministic ranking in whole numbers. The same input gives the same order everywhere."""

import re
from collections import Counter
from collections.abc import Collection, Iterable

from .corpus import Chunk, Corpus

_WORD = re.compile(r"[A-Za-z0-9_]+")
_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:(?:::|\.)[A-Za-z_][A-Za-z0-9_]*)*")
_STOP = frozenset(
    "a an and are as at be by can do does for from how if in into is it its of on or that the"
    " their there this to was what when where which who why will with".split()
)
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


class Statistics:
    """Term counts over exactly the chunks given, so nothing outside them shows through."""

    def __init__(self, corpus: Corpus, keys: Iterable[str], terms: Collection[str]) -> None:
        self.counts: dict[str, Counter[str]] = {}
        self.lengths: dict[str, int] = {}
        for key in keys:
            # Word counts of one passage depend on nothing else, so they can be kept.
            if key not in corpus.words:
                corpus.words[key] = Counter(_words(corpus.chunks[key]))
            words = corpus.words[key]
            self.lengths[key] = words.total()
            counts = Counter({term: words[term] for term in set(terms) if term in words})
            if counts:
                self.counts[key] = counts
        self.total = len(self.lengths)
        self.average = max(1, sum(self.lengths.values()) // max(1, self.total))
        self.frequency = Counter(term for counts in self.counts.values() for term in counts)

    def weight(self, term: str) -> int:
        """BM25 inverse document frequency. A term seen nowhere weighs the most."""
        seen = self.frequency[term]
        return log2(2 * (self.total + 1), 2 * seen + 1)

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


def coverage(stats: Statistics, key: str, terms: Collection[str]) -> int:
    """Share of the question's weight found in one chunk, in percent."""
    weights = {term: stats.weight(term) for term in set(terms)}
    seen = sum(weights[term] for term in stats.counts.get(key, {}))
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
    terms = tokens(question)
    chunks = [corpus.chunks[key] for key in sorted(allowed)]
    stats = Statistics(corpus, sorted(allowed), terms)
    scores = {key: (stats.score(key), "lexical") for key in stats.counts}
    wanted = [] if lexical_only else names(question)
    if wanted:
        top = max((score for score, _ in scores.values()), default=0)
        for chunk in chunks:
            hits = sum(matches(chunk, name) for name in wanted)
            if hits:
                base = scores.get(chunk.id, (0, ""))[0]
                scores[chunk.id] = (base + hits * (top + ONE), "symbol")
    order = sorted(scores, key=lambda key: (-scores[key][0], key))
    if not lexical_only:
        # Neighbours of the best few, through chunks the caller may read only.
        for key in order[:3]:
            for other in sorted(corpus.links.get(key, set()) & set(allowed)):
                share = scores[key][0] // 4 + (scores[other][0] if other in scores else 0)
                if other not in order[:3] and share > scores.get(other, (0, ""))[0]:
                    scores[other] = (share, scores[other][1] if other in scores else "graph")
        order = sorted(scores, key=lambda key: (-scores[key][0], key))
    kept: list[Chunk] = []
    for key in order:
        chunk = corpus.chunks[key]
        if len(kept) < limit and not any(_overlap(chunk, other) for other in kept):
            kept.append(chunk)
    return [(chunk.id, *scores[chunk.id]) for chunk in kept], stats, terms


def _overlap(one: Chunk, two: Chunk) -> bool:
    """The same lines twice help nobody. Claims are kept: they add a review state."""
    return (
        (one.repository, one.path) == (two.repository, two.path)
        and "claim" not in (one.evidence_class, two.evidence_class)
        and one.span[0] <= two.span[1]
        and two.span[0] <= one.span[1]
    )
