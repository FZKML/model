"""Join rankings and choose what goes into the context. Pure functions over permitted passages."""

import json
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from fzkml_common import ContractError, sha256
from repo_index import Index
from retrieval import Chunk, Corpus
from retrieval.rank import overlap
from retrieval.service import passage

SCALE = 10**9
CONFIDENCE = ("resolved", "ambiguous", "name-only")
"""Best first, as in ``repo_index``."""


def reciprocal(rankings: Iterable[Sequence[str]], constant: int = 60) -> list[tuple[str, int]]:
    """Reciprocal rank fusion: only places count, so scores of different kinds never meet."""
    if constant < 1:
        raise ContractError("invalid_settings")
    total = Counter[str]()
    for ranking in rankings:
        if len(set(ranking)) != len(ranking):
            raise ContractError("repeated_passage")
        for place, key in enumerate(ranking, 1):
            total[key] += SCALE // (constant + place)
    return sorted(total.items(), key=lambda row: (-row[1], row[0]))


def tokens_at_most(chunk: Chunk) -> int:
    """A limit that holds for any tokenizer that gives each token at least one byte of input.

    It counts the passage as ``prompt`` prints it, with citation and limitations. It is usually a few times
    too high. A real tokenizer needs an admitted model.
    """
    return len(json.dumps(passage(chunk, "semantic"), ensure_ascii=True, indent=1)) + 3


@dataclass
class Graph:
    """Edges with their confidence. ``Corpus.links`` has only the resolved ones."""

    edges: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    """From passage to passage: confidence, and the commit that the edge was read from."""

    def add(self, index: Index) -> None:
        commit = index.document["repository"]["commit"]
        for edge in index.document["edges"]:
            one, two, confidence = edge["source"], edge["target"], edge["confidence"]
            if one == two or confidence not in CONFIDENCE:
                continue
            for start, end in ((one, two), (two, one)):
                held = self.edges.setdefault(start, {})
                if end not in held or CONFIDENCE.index(confidence) < CONFIDENCE.index(held[end][0]):
                    held[end] = confidence, commit

    def near(self, key: str, corpus: Corpus, least: str) -> list[str]:
        """Neighbours, best confidence first. An edge read at another commit does not count."""
        chunk, found = corpus.chunks[key], dict.fromkeys(corpus.links.get(key, ()), 0)
        for other, (confidence, commit) in self.edges.get(key, {}).items():
            place = CONFIDENCE.index(confidence)
            if other in corpus.chunks and commit == chunk.commit and place <= CONFIDENCE.index(least):
                found[other] = min(place, found.get(other, place))
        return [other for _, other in sorted((place, other) for other, place in found.items())]


def choose(
    order: Sequence[str], chunks: Mapping[str, Chunk], *, limit: int, tokens: int, per_source: int,
    count: Callable[[Chunk], int] = tokens_at_most,
) -> list[str]:
    """The passages that fit: no repeats, and other files first once a file has had its share."""
    kept: list[str] = []
    waiting: list[str] = []
    used = Counter[str]()
    room = tokens

    def take(key: str) -> None:
        nonlocal room
        chunk = chunks[key]
        size = count(chunk)
        if size <= room and not any(repeats(chunk, chunks[other]) for other in kept):
            room -= size
            used[chunk.identity] += 1
            kept.append(key)

    for key in order:
        if len(kept) == limit:
            break
        if used[chunks[key].identity] >= per_source:
            waiting.append(key)
        else:
            take(key)
    for key in waiting:
        if len(kept) == limit:
            break
        take(key)
    # Those that waited go back to their place: diversity decides what is shown, not how good it is.
    return [key for key in order if key in kept]


def repeats(one: Chunk, two: Chunk) -> bool:
    """The same lines, or the same words in one project. A copy in another project is evidence of its own."""
    if "claim" in (one.evidence_class, two.evidence_class):
        return False
    return overlap(one, two) or (one.repository == two.repository and _said(one) == _said(two))


def _said(chunk: Chunk) -> str:
    return sha256(" ".join(chunk.text.split()).encode())


def expand(
    best: Sequence[str], corpus: Corpus, graph: Graph, reach: Collection[str], *, limit: int, least: str,
    classes: Collection[str],
) -> list[str]:
    """At most ``limit`` neighbours of the best passages, one step away and all in ``reach``."""
    found: list[str] = []
    for key in best:
        for other in graph.near(key, corpus, least):
            fits = other in reach and other not in best and other not in found
            if fits and corpus.chunks[other].evidence_class in classes and len(found) < limit:
                found.append(other)
    return found
