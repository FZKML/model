"""Compare ways of searching on the same questions, passages and rights, with the usual measures.

python -m semantic_retrieval.quality [--full]

The questions are public practice, written by the author of this code, and the models are stand-ins. The
figures show that the measuring works and where words alone fail. They are no evidence about real models.
"""

import argparse
import json
import resource
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from math import log2
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, sha256
from repo_index import MemorySource, RefTracker
from repo_index import build as build_index
from retrieval import Access, Corpus, Query
from retrieval.benchmark import ACTOR, CORE, NOW, OS, Grants, misquoted

from .service import SemanticService, Settings
from .synthetic import OverlapReranker, WordEmbedder
from .vectors import ONE

PRACTICE = Path(__file__).with_name("practice-1.0.0.json")
NAMES = {"core": CORE, "os": OS}
WAYS = ("lexical", "semantic", "fused", "fused_reranked")


@dataclass(frozen=True)
class Item:
    id: str
    topic: str
    project: str
    task: str
    split: str
    text: str
    expected: tuple[tuple[str, str, str, int], ...]
    """Repository, path, words the passage must hold, grade. Empty: it must abstain."""


class Desk:
    """The practice projects behind one service. ``benchmark.misquoted`` reads ``sources``."""

    def __init__(self, files: dict[str, dict[str, str]], way: str, settings: Settings | None = None) -> None:
        if way not in WAYS:
            raise ContractError("unknown_way")
        corpus, refs = Corpus(), RefTracker()
        self.sources: dict[str, MemorySource] = {}
        allowed = set()
        for name, contents in files.items():
            source = self.sources[NAMES[name]] = MemorySource(NAMES[name], contents)
            known = {path: "source:git_blob:" + sha256(f"{name}/{path}".encode())[7:] for path in contents}
            corpus.add(build_index(source), source.blob, known.get)
            refs.observe(NAMES[name], "main", source.commit, set())
            allowed |= set(known.values())
        self.corpus = corpus
        self.service = SemanticService(
            corpus, refs, ACTOR, embedder=WordEmbedder(), reranker=OverlapReranker() if way == "fused_reranked" else None,
            settings=replace(settings or Settings(), mode=way.split("_")[0]),
        )
        self.access: Access = Grants(allowed)

    def ask(self, text: str, limit: int = 10) -> Record:
        pins = {name: source.commit for name, source in self.sources.items()}
        return self.service.retrieve(self.access, Query(text, pins, limit=limit, max_characters=200_000), NOW)


def practice(path: Path = PRACTICE) -> tuple[dict[str, dict[str, str]], list[Item]]:
    document = json.loads(path.read_text())
    items = [
        Item(row["id"], row["topic"], row["project"], row["task"], row["split"], row["text"],
             tuple((NAMES[want["project"]], want["path"], want["holds"], want["grade"]) for want in row["expected"]))
        for row in document["questions"]
    ]
    return document["files"], items


def grades(item: Item, pack: Record) -> list[int]:
    """The grade of each returned passage, in order. A place counts once, at its first passage."""
    left, found = list(item.expected), []
    for row in pack["payload"]["passages"]:
        cited = row["citation"]
        # A line break in the source is no difference in words.
        text = " ".join(row["text"].split())
        hits = [want for want in left if want[:2] == (cited["repository"], cited["path"]) and want[2] in text]
        found.append(max((want[3] for want in hits), default=0))
        left = [want for want in left if want not in hits]
    return found


def gain(found: Sequence[int], wanted: Iterable[int], depth: int) -> float:
    """nDCG with the plain formula: 2^grade - 1, divided by the logarithm of the place."""
    def total(row: Iterable[int]) -> float:
        return sum((2**grade - 1) / log2(place + 1) for place, grade in enumerate(row, 1))

    best = total(sorted(wanted, reverse=True)[:depth])
    return total(found[:depth]) / best if best else 0.0


def summary(items: Sequence[Item], ask: Callable[[Item], Record]) -> dict[str, Any]:
    """Averages over the questions with an answer, and abstention over all of them."""
    asked = [(item, ask(item)) for item in items]
    answerable = [(item, grades(item, pack)) for item, pack in asked if item.expected]
    silent = {item.id for item, pack in asked if not pack["payload"]["passages"]}
    empty = {item.id for item in items if not item.expected}

    def mean(values: Iterable[float]) -> float | None:
        row = list(values)
        return round(sum(row) / len(row), 3) if row else None

    def recall(depth: int) -> float | None:
        return mean(sum(1 for grade in found[:depth] if grade) / len(item.expected) for item, found in answerable)

    return {
        "questions": len(items),
        "with_answer": len(answerable),
        "recall_at_5": recall(5),
        "recall_at_10": recall(10),
        "mrr": mean(next((1 / place for place, grade in enumerate(found, 1) if grade), 0.0) for _, found in answerable),
        "ndcg_at_10": mean(gain(found, [want[3] for want in item.expected], 10) for item, found in answerable),
        "abstained": len(silent),
        "abstention_precision": round(len(silent & empty) / len(silent), 3) if silent else None,
        "abstention_recall": round(len(silent & empty) / len(empty), 3) if empty else None,
    }


def sweep(files: dict[str, dict[str, str]], items: Sequence[Item], way: str) -> list[dict[str, int]]:
    """For each least similarity: questions answered with the right place, and questions wrongly answered."""
    if not items or any(item.split != "tuning" for item in items):
        raise ContractError("tuning_set_only")
    rows = []
    for least in (*range(1_000, 9_000, 500), ONE):
        desk = Desk(files, way, Settings(least_similarity=least))
        packs = [(item, desk.ask(item.text, 5)) for item in items]
        rows.append({
            "least_similarity": least,
            "right": sum(any(grades(item, pack)) for item, pack in packs if item.expected),
            "answered_without_source": sum(bool(pack["payload"]["passages"]) for item, pack in packs if not item.expected),
        })
    return rows


def calibrate(files: dict[str, dict[str, str]], items: Sequence[Item], way: str = "fused") -> int:
    """The lowest limit at which no more unanswerable questions get an answer than with words alone (#167)."""
    rows = sweep(files, items, way)
    words = sweep(files, items, "lexical")[-1]["answered_without_source"]
    return next(row["least_similarity"] for row in rows if row["answered_without_source"] <= words)


def measure(full: bool = False) -> dict[str, Any]:
    files, items = practice()
    tuning, test = ([item for item in items if item.split == split] for split in ("tuning", "test"))
    least = calibrate(files, tuning)
    report: dict[str, Any] = {
        "least_similarity": least, "tuning": len(tuning), "test": len(test), "sweep": sweep(files, tuning, "fused"),
        "ways": {},
    }
    for way in WAYS:
        desk = Desk(files, way, Settings(least_similarity=least))
        times: list[float] = []
        wrong = citations = 0
        packs: dict[str, Record] = {}
        desk.ask("What must happen first?")  # Vectors and indexes exist from here on.
        for item in items:
            start = time.perf_counter()
            pack = packs[item.id] = desk.ask(item.text)
            times.append(time.perf_counter() - start)
            citations += len(pack["payload"]["passages"])
            wrong += misquoted(desk, pack)

        def ask(item: Item, packs: dict[str, Record] = packs) -> Record:
            return packs[item.id]

        times.sort()
        row = {
            "test": summary(test, ask), "tuning": summary(tuning, ask),
            "citations": citations, "citations_wrong": wrong,
            "ms": {"median": round(times[len(times) // 2] * 1000, 1), "p95": round(times[len(times) * 95 // 100] * 1000, 1)},
            "vector_bytes": desk.service.kept()["vector_bytes"],
        }
        if full:
            for group in ("project", "task", "topic"):
                names = sorted({getattr(item, group) for item in items})
                row[f"by_{group}"] = {
                    name: summary([item for item in items if getattr(item, group) == name], ask) for name in names
                }
        report["ways"][way] = row
    report["peak_rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    return report


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m semantic_retrieval.quality", description=__doc__)
    parser.add_argument("--full", action="store_true", help="also by project, kind of question and topic")
    print(json.dumps(measure(parser.parse_args().full), indent=1))


if __name__ == "__main__":
    main()
