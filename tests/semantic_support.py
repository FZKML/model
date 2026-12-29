"""Two small projects with invented text, readers with different rights, and models that misbehave."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

from fzkml_common import Record, sha256
from repo_index import MemorySource, RefTracker
from repo_index import build as build_index
from retrieval import Corpus, Query
from retrieval.benchmark import ACTOR, CORE, NOW, OS, Grants
from semantic_retrieval import Answer, Graph, Model, SemanticService, Settings
from semantic_retrieval.synthetic import OverlapReranker, WordEmbedder

SECRET = "zebrafinch"
FILES = {
    CORE: {
        "specs/seeds.md": "# Seeds\n\n## Erasure\n\nSeeds are wiped when the round closes.\n",
        "specs/limits.md": "# Limits\n\n## Update\n\nEvery vombat must stay below 7 units.\n",
        "docs/copy.md": "# Copy\n\n## Again\n\nSeeds are   wiped when the round closes.\n",
        "docs/long.md": "# Long\n\n" + "\n".join(
            f"## Part {number}\n\nThe crane lifts load {number} at the quay.\n" for number in range(6)
        ),
        "docs/crane.md": "# Crane\n\n## Safety\n\nThe crane stops when the load swings.\n",
        "docs/secret.md": f"# Hidden\n\n## Plan\n\nThe {SECRET} crane lifts seeds at the quay.\n",
    },
    OS: {"docs/seeds.md": "# Seeds\n\n## Erasure\n\nSeeds are wiped when the round closes.\n"},
}
LOW = Settings(mode="fused", least_similarity=1_500)


def identity(name: str, path: str) -> str:
    return "source:git_blob:" + sha256(f"{name}/{path}".encode())[7:]


class Spy(WordEmbedder):
    """The ordinary stand-in, with hooks. ``seen`` holds every text that reached it."""

    def __init__(self, change: Callable[[list[list[Any]]], Any] | None = None, **model: Any) -> None:
        super().__init__(64)
        self.model = replace(self.model, **model)
        self.change, self.seen = change, list[str]()
        self.fail: Exception | None = None
        self.before: Callable[[], None] = lambda: None

    def embed(self, texts: Sequence[str]) -> Answer:
        self.before()
        if self.fail:
            raise self.fail
        self.seen += texts
        rows = super().embed(texts).rows
        return Answer(self.model.digest, self.change([list(row) for row in rows]) if self.change else rows)


class Judge(OverlapReranker):
    def __init__(self, change: Callable[[list[int]], Any] | None = None) -> None:
        super().__init__()
        self.change, self.seen = change, list[tuple[str, tuple[str, ...]]]()
        self.fail: Exception | None = None
        self.before: Callable[[], None] = lambda: None

    def score(self, question: str, passages: Sequence[str]) -> Answer:
        self.before()
        if self.fail:
            raise self.fail
        self.seen.append((question, tuple(passages)))
        rows = super().score(question, passages).rows
        return Answer(self.model.digest, self.change(list(rows)) if self.change else rows)


class Rights(Grants):
    """The stand-in of #17, with rights for each operation on its own."""

    def __init__(self, allowed: Any) -> None:
        super().__init__(allowed)
        self.refused = set[tuple[str, str]]()

    def refuse(self, operation: str, source: str) -> None:
        self.refused.add((operation, source))
        self.engine.store.epoch += 1

    def permitted(self, operation: str, identities: Any, now: str) -> dict[str, str]:
        found = super().permitted(operation, identities, now)
        return {key: value for key, value in found.items() if (operation, key) not in self.refused}

    def hold(self, operations: Any, identities: Any, now: str) -> Any:
        wanted = set(identities)
        if any(set(self.permitted(name, wanted, now)) != wanted for name in operations):
            return super().hold(operations, {"source:none"}, now)
        return super().hold(operations, wanted, now)


class World:
    def __init__(
        self, embedder: Any = None, reranker: Any = None, settings: Settings = LOW, files: Any = None, graph: Graph | None = None,
    ) -> None:
        self.corpus, refs = Corpus(), RefTracker()
        self.pins = {}
        everything = set()
        for name, contents in (files or FILES).items():
            source = MemorySource(name, contents)
            self.corpus.add(build_index(source), source.blob, lambda path, name=name: identity(name, path))
            refs.observe(name, "main", source.commit, set())
            self.pins[name] = source.commit
            everything |= {identity(name, path) for path in contents}
        self.embedder = embedder or Spy()
        self.everything = everything
        self.service = SemanticService(
            self.corpus, refs, ACTOR, embedder=self.embedder, reranker=reranker, settings=settings, graph=graph or Graph(),
        )
        self.reader = Rights(everything - {identity(CORE, "docs/secret.md")})

    def ask(self, text: str, access: Rights | None = None, **options: Any) -> Record:
        return self.service.retrieve(access or self.reader, Query(text, self.pins, **options), NOW)


def places(pack: Record) -> list[str]:
    return [row["citation"]["path"] for row in pack["payload"]["passages"]]


def about(pack: Record) -> tuple[str, list[str]]:
    search = pack["payload"]["search"]
    return search["used"], search["downgraded"]


__all__ = ["CORE", "FILES", "LOW", "NOW", "OS", "SECRET", "Judge", "Model", "Rights", "Spy", "World", "about", "identity", "places"]
