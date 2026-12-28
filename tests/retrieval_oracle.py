"""Search as it was at 39bb59d, kept word for word to compare the faster one with (#159).

It reads every permitted passage for every question. Do not improve it. Only the imports, the place
of the word counts and the name of the cache differ.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError, Record, canonical, sha256
from retrieval import Access, Chunk, Corpus, Query, Service
from retrieval.service import ENOUGH, _Abstain, _Changed

_WORD = re.compile(r"[A-Za-z0-9_]+")
_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:(?:::|\.)[A-Za-z_][A-Za-z0-9_]*)*")
_STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how", "if", "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "their", "there", "this", "to", "was", "what", "when", "where", "which", "who", "why", "will", "with"]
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


_COUNTED: dict[Chunk, Counter[str]] = {}


class Statistics:
    """Term counts over exactly the chunks given, so nothing outside them shows through."""

    def __init__(self, corpus: Corpus, keys: Iterable[str], terms: Collection[str]) -> None:
        self.counts: dict[str, Counter[str]] = {}
        self.lengths: dict[str, int] = {}
        for key in keys:
            # Word counts of one passage depend on nothing else, so they can be kept.
            chunk = corpus.chunks[key]
            words = _COUNTED.get(chunk)
            if words is None:
                words = _COUNTED[chunk] = Counter(_words(chunk))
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


@dataclass
class OldService(Service):
    old_cache: dict[str, tuple[int, list[tuple[str, int, str]], bool]] = field(default_factory=dict)

    def _attempt(
        self, access: Access, query: Query, now: str, steps: list[dict[str, Any]]
    ) -> Record:
        def permitted(
            boundary: str, keys: list[str], operation: str = "retrieval"
        ) -> dict[str, str]:
            self.watch(boundary)
            identities = {self.corpus.chunks[key].identity for key in keys}
            allowed = access.permitted(operation, identities, now)
            steps.append(
                {
                    "boundary": boundary,
                    "sources": len(identities),
                    "permitted": len(allowed),
                }
            )
            return allowed

        # 1. Before searching: unreadable chunks never reach the ranker or its statistics.
        scoped = [
            key
            for key, chunk in self.corpus.chunks.items()
            if chunk.repository in query.revisions and chunk.standing(now, access.epoch)
        ]
        allowed = permitted("before_search", scoped)
        keys = [key for key in scoped if self.corpus.chunks[key].identity in allowed]
        seen = {self.corpus.chunks[key].repository for key in keys}
        if any(not self._current(name, query.revisions[name]) for name in sorted(seen)):
            raise _Abstain("revision_not_current")
        if not keys:
            raise _Abstain("no_permitted_answer")
        ranked, enough = self._search(access, query, keys, allowed, now)
        if not enough:
            raise _Abstain("no_permitted_answer")

        # 2. After ranking: a withdrawal since then also taints the scores, so search again.
        found = [key for key, _, _ in ranked]
        if len(permitted("after_ranking", found)) != len(self._identities(found)):
            raise _Changed

        # 3. Before the context exists: putting text in front of a model is its own operation.
        usable = permitted("before_context", found, "rag")
        chosen = [row for row in ranked if self.corpus.chunks[row[0]].identity in usable]
        if not chosen:
            raise _Abstain("no_permitted_answer")
        identities = self._identities([key for key, _, _ in chosen])
        try:
            with access.hold(("retrieval", "rag"), identities, now):
                return self._pack(access, query, chosen, [allowed, usable], now, "retrieved")
        except ContractError as error:
            if error.code == "context_not_permitted":
                raise _Changed from None
            raise

    def _search(
        self, access: Access, query: Query, keys: list[str], allowed: dict[str, str], now: str
    ) -> tuple[list[tuple[str, int, str]], bool]:
        epoch = access.epoch
        self.old_cache = {key: row for key, row in self.old_cache.items() if row[0] == epoch}
        grants = {
            grant
            for record in access.decisions
            if record["envelope"]["digest"] in allowed.values()
            for grant in record["payload"]["grants"]
        }
        partition = sha256(
            canonical(
                {
                    "principal": access.principal,
                    "purpose": access.purpose,
                    "audience": access.audience,
                    "grants": sorted(grants),
                    "epoch": epoch,
                    "corpus": self.corpus.epoch,
                    "expired": sorted(
                        key
                        for key, chunk in self.corpus.chunks.items()
                        if not chunk.standing(now, epoch)
                    ),
                    "projects": sorted(query.revisions),
                    "text": query.text,
                    "limit": query.limit,
                    "lexical_only": query.lexical_only,
                }
            )
        )
        if partition not in self.old_cache:
            ranked, stats, terms = rank(
                self.corpus, keys, query.text, limit=query.limit, lexical_only=query.lexical_only
            )
            enough = (
                bool(ranked) and max(coverage(stats, row[0], terms) for row in ranked) >= ENOUGH
            )
            if enough and not query.lexical_only:
                # A name that nothing readable defines or mentions means the source is missing.
                chunks = [self.corpus.chunks[key] for key, _, _ in ranked]
                enough = all(
                    any(matches(chunk, name) or name in chunk.text for chunk in chunks)
                    for name in names(query.text)
                )
            self.old_cache[partition] = epoch, ranked, enough
        return self.old_cache[partition][1:]
