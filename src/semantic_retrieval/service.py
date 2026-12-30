"""Search by words and by meaning, on top of ``retrieval.Service`` and with all of its checks."""

from collections.abc import Callable, Collection, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any

from fzkml_common import ContractError, Record
from retrieval import Access, Query, Service
from retrieval.bounded import Bounded
from retrieval.service import Changed, Permit, Reader

from .fusion import CONFIDENCE, Graph, choose, expand, reciprocal
from .hints import Hints
from .provider import Answer, Embedder, Model, Reranker, Unavailable, admit
from .vectors import ONE, Partition, Vector, checked

MODES = ("lexical", "semantic", "fused")
BATCH = 64


@dataclass(frozen=True)
class Settings:
    mode: str = "lexical"
    depth: int = 50
    """Candidates from each ranking."""
    rerank_depth: int = 20
    fusion: int = 60
    least_similarity: int = 5_000
    """Below this a passage is no semantic hit (of 10,000). Set it with ``quality.calibrate`` for each model."""
    per_source: int = 2
    """Passages from one file while other files still have candidates."""
    tokens: int = 12_000
    neighbours: int = 2
    least_confidence: str = "resolved"
    neighbour_classes: tuple[str, ...] = ("implementation", "test", "specification", "decision", "claim")
    partitions: int = 8
    vector_bytes: int = 256 << 20
    lexical_anchor: bool = False
    """For a calibrated route, use semantic ranking only on the exact lexical evidence set."""

    def __post_init__(self) -> None:
        if (
            self.mode not in MODES
            or self.least_confidence not in CONFIDENCE
            or not 1 <= self.rerank_depth <= self.depth <= 200
            or not 0 < self.least_similarity <= ONE
            or min(self.fusion, self.per_source, self.tokens) < 1
            or min(self.neighbours, self.partitions, self.vector_bytes) < 0
        ):
            raise ContractError("invalid_settings")


class _Downgrade(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class SemanticService(Service):
    """``retrieve``, ``export`` and the four rights checks are those of ``Service``.

    Two checks more: ``embedding`` before a text becomes a vector, ``rag`` before a reranker reads it.
    """

    embedder: Embedder | None = None
    reranker: Reranker | None = None
    settings: Settings = Settings()
    graph: Graph = field(default_factory=Graph)
    hints: Hints | None = None
    _counterevidence: ContextVar[tuple[tuple[str, str], ...]] = field(init=False, repr=False)
    _vectors: Bounded[Reader, Partition] = field(init=False, repr=False)
    _models: dict[str, Model] = field(init=False, repr=False)
    _about: dict[str, Any] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        self._vectors = Bounded(self.settings.partitions, self.settings.vector_bytes)
        # Fixed here. A provider that later names another model is not believed.
        self._models = {}
        if self.embedder is not None:
            self._models["embedding"] = admit(self.embedder.model, "embedding")
        if self.reranker is not None:
            self._models["reranking"] = admit(self.reranker.model, "reranking")
        if self.settings.mode != "lexical" and self.embedder is None:
            raise ContractError("model_missing")
        self._counterevidence = ContextVar("counterevidence", default=())
        self._start(self.settings.mode)

    def retrieve(self, access: Access, query: Query, now: str) -> Record:
        self._start("lexical" if query.lexical_only else self.settings.mode)
        return super().retrieve(access, query, now)

    # What the pack says about the search

    def _start(self, mode: str) -> None:
        self._counterevidence.set(())
        self._about = {"requested": self.settings.mode, "used": mode, "downgraded": [], "models": []}

    def _described(self) -> dict[str, Any]:
        return {"schema_version": "1.1.0", "search": self._about}

    def _used(self, model: Model) -> None:
        if model.described() not in self._about["models"]:
            self._about["models"].append(model.described())

    # Search

    def _search(
        self, access: Access, query: Query, reader: Reader, allowed: dict[str, str], lapsed: frozenset[str],
        permitted: Permit, now: str,
    ) -> tuple[list[tuple[str, int, str]], bool]:
        def by_words(limit: int) -> tuple[list[tuple[str, int, str]], bool]:
            wanted = replace(query, limit=limit)
            return super(SemanticService, self)._search(access, wanted, reader, allowed, lapsed, permitted, now)

        mode = "lexical" if query.lexical_only else self.settings.mode
        self._start(mode)
        found, enough = by_words(query.limit)
        if mode == "lexical":
            held = self._vectors.get(reader)
            if held is not None and held.epoch != access.epoch:
                self._vectors.pop(reader)  # It may hold what was withdrawn, and this question will not look.
            return found, enough
        if self.settings.lexical_anchor and not enough:
            self._start("lexical")
            self._about["downgraded"].append("lexical_anchor_missing")
            return found, enough
        if self.settings.lexical_anchor and sum(len(self.corpus.chunks[key].text) for key, _, _ in found) > query.max_characters:
            # The downstream character packer is order-dependent if it has to drop anything.
            self._start("lexical")
            self._about["downgraded"].append("lexical_context_budget")
            return found, enough
        epoch = access.epoch
        reach = self._reach(reader[-1], frozenset(allowed), lapsed)
        try:
            near = self._near(access, query, reader, reach, permitted, now)
        except _Downgrade as error:
            self._start("lexical")
            self._about["downgraded"].append(error.code)
            if enough and self.hints is not None:
                keys = [key for key, _, _ in found]
                self._hinted(access, query, keys, reach, now)
                if not self._paired(keys):
                    return [], False
            return found, enough
        how = {key: "semantic" for key, _ in near}
        rankings = [[key for key, _ in near]]
        if mode == "fused":
            words, _ = by_words(self.settings.depth)
            how |= {key: way for key, _, way in words}
            rankings.append([key for key, _, _ in words])
        order = reciprocal(rankings, self.settings.fusion)
        scores, ranked = dict(order), [key for key, _ in order]
        if not near and not enough:
            return [], False
        ranked = self._reranked(access, query, ranked, permitted, now)
        chunks = self.corpus.chunks
        ranked = self._hinted(access, query, ranked, reach, now)
        extra = expand(
            ranked[:3], self.corpus, self.graph, reach, limit=self.settings.neighbours,
            least=self.settings.least_confidence, classes=self.settings.neighbour_classes,
        )
        new = [key for key in extra if key not in scores]
        kept = choose(
            ranked + new, chunks, limit=query.limit, tokens=self.settings.tokens, per_source=self.settings.per_source,
        )
        if access.epoch != epoch:
            raise Changed  # A vector or a text that took part may no longer be used that way.
        rows = [(key, scores.get(key, 0), how.get(key, "graph")) for key in kept]
        names_match = bool(rows) and self._names_found(query, kept)
        if not self._paired(kept):
            return [], False
        if self.settings.lexical_anchor and (not names_match or set(kept) != {key for key, _, _ in found}):
            if not self._paired({key for key, _, _ in found}):
                return [], False
            self._start("lexical")
            self._about["downgraded"].append("evidence_set_changed")
            return found, enough
        return rows, names_match

    def _hinted(self, access: Access, query: Query, ranked: list[str], reach: set[str], now: str) -> list[str]:
        if self.hints is None:
            return ranked
        chunks = self.corpus.chunks
        if any(key not in chunks for key in ranked) or not reach <= chunks.keys():
            raise Changed
        exportable = access.permitted("rag", {chunks[key].identity for key in reach}, now)
        if not reach <= chunks.keys():
            raise Changed
        allowed = {key for key in reach if chunks[key].identity in exportable}
        ordered, pairs = self.hints.order(query.text, ranked, chunks, allowed)
        self._counterevidence.set(tuple(pairs))
        return list(dict.fromkeys([*(key for pair in pairs for key in pair), *ordered]))

    def _paired(self, keys: Collection[str]) -> bool:
        return all(left in keys and right in keys for left, right in self._counterevidence.get())

    def _pack(
        self, access: Access, query: Query, rows: list[tuple[str, int, str]], used: list[dict[str, str]],
        now: str, reason: str,
    ) -> Record:
        if rows and self._counterevidence.get():
            # Use the same character budget as Service, after its final permissions filtered the candidate rows.
            room, chosen = query.max_characters, set()
            for key, _, _ in rows:
                size = len(self.corpus.chunks[key].text)
                if size <= room:
                    room -= size
                    chosen.add(key)
            if not self._paired(chosen):
                return super()._pack(access, query, [], [], now, "counterevidence_unavailable")
        return super()._pack(access, query, rows, used, now, reason)

    def _near(
        self, access: Access, query: Query, reader: Reader, reach: set[str], permitted: Permit, now: str
    ) -> list[tuple[str, int]]:
        """Passages whose vectors are close to the question's. Brings this reader's vectors up to date first."""
        assert self.embedder is not None
        model, chunks = self._models["embedding"], self.corpus.chunks
        usable = permitted("before_embedding", {chunks[key].identity for key in reach}, "embedding")
        wanted = {key for key in reach if key in chunks and chunks[key].identity in usable}
        # Taken out first: if anything below fails, this reader's vectors are gone.
        held = self._vectors.pop(reader) or Partition()
        if not wanted:
            raise _Downgrade("embedding_not_permitted")
        if not self._vectors.make_room(Partition.estimate(len(wanted), model.dimensions)):
            raise _Downgrade("vectors_too_large")
        held.epoch = access.epoch
        for key in held.vectors.keys() - wanted:
            del held.vectors[key]
        missing = sorted(wanted - held.vectors.keys())
        for start in range(0, len(missing), BATCH):
            batch = missing[start : start + BATCH]
            texts = [model.passage_prefix + chunks[key].text for key in batch]
            sources = {chunks[key].identity for key in batch}
            with _Held(access, ("retrieval", "embedding"), sources, now):
                held.vectors.update(zip(batch, self._embedded(texts), strict=True))
        [asked] = self._embedded([model.query_prefix + query.text])
        if not self._vectors.put(reader, held, held.size):
            raise _Downgrade("vectors_too_large")
        self._used(model)
        return held.nearest(asked, self.settings.least_similarity, self.settings.depth)

    def _embedded(self, texts: list[str]) -> list[Vector]:
        assert self.embedder is not None
        embed, model = self.embedder.embed, self._models["embedding"]
        vectors: list[Vector] = _guarded("embedding", lambda: checked(model, embed(texts), len(texts)))
        return vectors

    def _reranked(self, access: Access, query: Query, ranked: list[str], permitted: Permit, now: str) -> list[str]:
        """The first few in the reranker's order, or all as they were if it fails. It adds and removes nothing."""
        if self.reranker is None or query.lexical_only:
            return ranked
        head, chunks, model = ranked[: self.settings.rerank_depth], self.corpus.chunks, self._models["reranking"]
        usable = permitted("before_reranking", {chunks[key].identity for key in head}, "rag")
        head = [key for key in head if key in chunks and chunks[key].identity in usable]
        if not head:
            return ranked
        score = self.reranker.score
        with _Held(access, ("retrieval", "rag"), {chunks[key].identity for key in head}, now):
            texts = [chunks[key].text for key in head]
            try:
                values = _guarded("reranking", lambda: _scores(model, score(query.text, texts), len(texts)))
            except _Downgrade as error:
                self._about["downgraded"].append(error.code)
                return ranked
        self._used(model)
        order = iter([key for _, _, key in sorted((-value, place, key) for place, (key, value) in
                                                  enumerate(zip(head, values, strict=True)))])
        # Those that it may not read keep their places.
        return [next(order) if key in set(head) else key for key in ranked]

    # Forgetting

    def _turn(self, epoch: int, reader: Reader) -> None:
        if self._epoch != epoch:
            self._vectors.discard(lambda key: key != reader)
        super()._turn(epoch, reader)

    def _leave(self, reader: Reader) -> None:
        super()._leave(reader)
        self._vectors.pop(reader)

    def _forget(self, keys: Collection[str]) -> None:
        super()._forget(keys)
        for reader in self._vectors:
            held = self._vectors.pop(reader)
            assert held is not None
            for key in held.vectors.keys() & set(keys):
                del held.vectors[key]
            self._vectors.put(reader, held, held.size)

    def kept(self) -> dict[str, int]:
        return super().kept() | {"partitions": len(self._vectors), "vector_bytes": self._vectors.used}


class _Held:
    """``Access.hold``, where a right that went missing means: search again."""

    def __init__(self, access: Access, operations: tuple[str, ...], sources: Iterable[str], now: str) -> None:
        self._hold = access.hold(operations, sources, now)

    def __enter__(self) -> None:
        try:
            self._hold.__enter__()
        except ContractError as error:
            if error.code == "context_not_permitted":
                raise Changed from None
            raise

    def __exit__(self, *failure: object) -> bool | None:
        return self._hold.__exit__(*failure)


def _scores(model: Model, answer: Answer, count: int) -> list[int]:
    if answer.model != model.digest:
        raise ContractError("model_changed")
    if len(answer.rows) != count:
        raise ContractError("score_count_mismatch")
    if any(type(value) is not int or abs(value) > 1 << 53 for value in answer.rows):
        raise ContractError("score_not_a_whole_number")
    return list(answer.rows)


def _guarded(role: str, call: Callable[[], Any]) -> Any:
    """No message of a provider goes further. It could hold text of a passage."""
    try:
        return call()
    except ContractError as error:
        raise _Downgrade(f"{role}_{error.code}") from None
    except Unavailable:
        raise _Downgrade(f"{role}_unavailable") from None
    except Exception:  # noqa: BLE001 - whatever it raises, search by words still works
        raise _Downgrade(f"{role}_failed") from None
