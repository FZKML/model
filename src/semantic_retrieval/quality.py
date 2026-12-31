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
WAYS = ("lexical", "semantic", "fused", "fused_reranked", "guarded_fused", "guarded_reranked")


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

    def __init__(
        self, files: dict[str, dict[str, str]], way: str, settings: Settings | None = None,
        *, denied: frozenset[tuple[str, str]] = frozenset(),
    ) -> None:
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
            allowed.update(source for path, source in known.items() if (name, path) not in denied)
        self.corpus = corpus
        guarded = way.startswith("guarded_")
        self.service = SemanticService(
            corpus, refs, ACTOR, embedder=WordEmbedder(),
            reranker=OverlapReranker() if way.endswith("reranked") else None,
            settings=replace(settings or Settings(), mode="fused" if guarded else way.split("_")[0],
                             lexical_anchor=guarded),
        )
        self.access: Access = Grants(allowed)

    def ask(self, text: str, limit: int = 10, *, project: str | None = None) -> Record:
        pins = {name: source.commit for name, source in self.sources.items()
                if project is None or name == NAMES[project]}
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
    return [max((want[3] for want in hits), default=0) for hits in evidence(item, pack)]


def evidence(item: Item, pack: Record) -> list[set[tuple[str, str, str, int]]]:
    """Distinct required evidence first recovered at each rank."""
    left, found = set(item.expected), []
    for row in pack["payload"]["passages"]:
        cited = row["citation"]
        # A line break in the source is no difference in words.
        text = " ".join(row["text"].split())
        hits = {want for want in left if want[:2] == (cited["repository"], cited["path"]) and want[2] in text}
        found.append(hits)
        left.difference_update(hits)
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
    recovered = [(item, evidence(item, pack)) for item, pack in asked if item.expected]
    silent = {item.id for item, pack in asked if not pack["payload"]["passages"]}
    empty = {item.id for item in items if not item.expected}

    def mean(values: Iterable[float]) -> float | None:
        row = list(values)
        return round(sum(row) / len(row), 3) if row else None

    def recall(depth: int) -> float | None:
        return mean(sum(map(len, found[:depth])) / len(set(item.expected)) for item, found in recovered)

    return {
        "questions": len(items),
        "with_answer": len(answerable),
        "recall_at_5": recall(5),
        "recall_at_10": recall(10),
        "precision_at_5": mean(sum(grade > 0 for grade in found[:5]) / 5 for _, found in answerable),
        "sufficient": sum(sum(map(len, found)) == len(set(item.expected)) for item, found in recovered),
        "unsupported_contexts": sum(bool(pack["payload"]["passages"]) and not any(grades(item, pack))
                                    for item, pack in asked),
        "abstention_confusion": {"true_positive": len(silent & empty), "false_positive": len(silent - empty),
                                 "false_negative": len(empty - silent), "true_negative": len(items) - len(silent | empty)},
        "mrr": mean(next((1 / place for place, grade in enumerate(found, 1) if grade), 0.0) for _, found in answerable),
        "ndcg_at_10": mean(gain(found, [want[3] for want in item.expected], 10) for item, found in answerable),
        "abstained": len(silent),
        "abstention_precision": round(len(silent & empty) / len(silent), 3) if silent else None,
        "abstention_recall": round(len(silent & empty) / len(empty), 3) if empty else None,
    }


def sweep(
    files: dict[str, dict[str, str]], items: Sequence[Item], way: str,
    *, denied: frozenset[tuple[str, str]] = frozenset(), scoped: bool = False,
) -> list[dict[str, int]]:
    """For each least similarity: questions answered with the right place, and questions wrongly answered."""
    if not items or any(item.split != "tuning" for item in items):
        raise ContractError("tuning_set_only")
    rows = []
    for least in (*range(1_000, 9_000, 500), ONE):
        desk = Desk(files, way, Settings(least_similarity=least), denied=denied)
        packs = [(item, desk.ask(item.text, 5, project=item.project if scoped else None)) for item in items]
        rows.append({
            "least_similarity": least,
            "right": sum(any(grades(item, pack)) for item, pack in packs if item.expected),
            "answered_without_source": sum(bool(pack["payload"]["passages"]) for item, pack in packs if not item.expected),
        })
    return rows


def calibrate(
    files: dict[str, dict[str, str]], items: Sequence[Item], way: str = "fused",
    *, denied: frozenset[tuple[str, str]] = frozenset(), scoped: bool = False,
) -> int:
    """The lowest limit at which no more unanswerable questions get an answer than with words alone (#167)."""
    rows = sweep(files, items, way, denied=denied, scoped=scoped)
    words = sweep(files, items, "lexical", denied=denied, scoped=scoped)[-1]["answered_without_source"]
    return next(row["least_similarity"] for row in rows if row["answered_without_source"] <= words)


def measure(full: bool = False) -> dict[str, Any]:
    files, items = practice()
    tuning, test = ([item for item in items if item.split == split] for split in ("tuning", "test"))
    least = calibrate(files, tuning)
    report: dict[str, Any] = {
        "least_similarity": least, "tuning": len(tuning), "test": len(test), "sweep": sweep(files, tuning, "fused"),
        "ways": {},
    }
    baseline: dict[str, Record] = {}
    for way in WAYS:
        desk = Desk(files, way, Settings(least_similarity=least))
        times: list[float] = []
        wrong = citations = 0
        invalid: set[str] = set()
        packs: dict[str, Record] = {}
        desk.ask("What must happen first?")  # Vectors and indexes exist from here on.
        for item in items:
            start = time.perf_counter()
            pack = packs[item.id] = desk.ask(item.text)
            times.append(time.perf_counter() - start)
            citations += len(pack["payload"]["passages"])
            if errors := misquoted(desk, pack):
                wrong += errors
                if item.split == "test":
                    invalid.add(item.id)
        if way == "lexical":
            baseline = packs

        def ask(item: Item, packs: dict[str, Record] = packs) -> Record:
            return packs[item.id]

        times.sort()
        row = {
            "test": summary(test, ask), "tuning": summary(tuning, ask),
            "citations": citations, "citations_wrong": wrong,
            "ms": {"median": round(times[len(times) // 2] * 1000, 1), "p95": round(times[len(times) * 95 // 100] * 1000, 1)},
            "vector_bytes": desk.service.kept()["vector_bytes"],
            "paired": paired_safety(test, baseline, packs, invalid=frozenset(invalid)),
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


def paired_safety(
    items: Sequence[Item], baseline: dict[str, Record], other: dict[str, Record], *,
    invalid: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Require clean citations and retain the evidence the lexical arm recovered for each case."""
    from evaluation_planning import interval

    ids = {item.id for item in items}
    if len(ids) != len(items) or not (ids <= baseline.keys() and ids <= other.keys() and invalid <= ids):
        raise ContractError("unmatched_practice_cases")

    groups: dict[str, bool] = {}
    introduced = lost = gains = lost_evidence = 0
    for item in items:
        old, new = baseline[item.id], other[item.id]
        expected = set(item.expected)
        before, after = set().union(*evidence(item, old)), set().union(*evidence(item, new))
        added = bool(new["payload"]["passages"]) and not after and (not old["payload"]["passages"] or bool(before))
        dropped = bool(expected) and before == expected and after != expected
        lost_here = bool(before - after)
        introduced += added
        lost += dropped
        lost_evidence += lost_here
        gains += bool(expected) and after == expected and before != expected
        family = item.id.rsplit(":", 1)[0]
        groups[family] = groups.get(family, True) and not (added or lost_here or item.id in invalid)
    return {
        "introduced_unsupported_contexts": introduced, "lost_sufficient_contexts": lost, "gained_sufficient_contexts": gains,
        "cases_with_lost_evidence": lost_evidence, "invalid_citation_or_scope_cases": len(invalid),
        "families": len(groups), "family_no_regression_basis_points": interval(sum(groups.values()), len(groups)) if groups else None,
        "decision": "candidate_rejected" if introduced or lost_evidence or invalid else
                    "benefit_not_shown" if not gains else "practice_gain",
    }


def generated(seed: int) -> dict[str, Any]:
    from .families import suites

    split = suites(seed)
    # The tuning desk cannot read test documents, queries or labels.
    files, tuning, denied = split["tuning"]
    least = calibrate(files, tuning, denied=denied, scoped=True)
    files, items, denied = split["test"]
    denied_citations = {(NAMES[project], path) for project, path in denied}
    groups: dict[str, dict[str, list[Item]]] = {name: {} for name in ("family", "project", "task", "topic")}
    for item in items:
        for group, value in (("family", item.id.rsplit(":", 1)[0]), ("project", item.project),
                             ("task", item.task), ("topic", item.topic)):
            groups[group].setdefault(value, []).append(item)
    baseline: dict[str, Record] = {}
    ways = {}
    for way in WAYS:
        desk = Desk(files, way, Settings(least_similarity=least), denied=denied)
        packs = {}
        timings = []
        for item in items:
            start = time.perf_counter()
            packs[item.id] = desk.ask(item.text, project=item.project)
            timings.append(time.perf_counter() - start)
        if way == "lexical":
            baseline = packs
        timings.sort()
        bad_citations = {item.id: misquoted(desk, packs[item.id]) for item in items}
        restricted = {
            item.id: sum((row["citation"]["repository"], row["citation"]["path"]) in denied_citations
                         for row in packs[item.id]["payload"]["passages"])
            for item in items
        }
        invalid = frozenset(item.id for item in items if bad_citations[item.id] or restricted[item.id] or any(
            row["citation"]["repository"] != NAMES[item.project] for row in packs[item.id]["payload"]["passages"]))
        ways[way] = {
            "all": summary(items, lambda item: packs[item.id]),
            **{f"by_{group}": {name: summary(subset, lambda item: packs[item.id])
                               for name, subset in sorted(values.items())} for group, values in groups.items()},
            "contradictions_with_both_passages": sum(sum(map(len, evidence(item, packs[item.id]))) == len(set(item.expected))
                                                     for item in items if item.task == "contradiction"),
            "citations_wrong": sum(bad_citations.values()),
            "restricted_passages": sum(restricted.values()),
            "latency_p95_ms": round(1000 * timings[-(-95 * len(timings) // 100) - 1], 3),
            "vector_bytes": desk.service.kept()["vector_bytes"],
            "paired": paired_safety(items, baseline, packs, invalid=invalid),
        }
    return {"seed": seed, "development": True, "tuning_cases": len(tuning), "test_cases": len(items),
            "least_similarity": least, "ways": ways, "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            "default": "lexical"}


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m semantic_retrieval.quality", description=__doc__)
    parser.add_argument("--full", action="store_true", help="also by project, kind of question and topic")
    parser.add_argument("--generated", action="store_true", help="use family-disjoint synthetic revisions")
    parser.add_argument("--seed", type=int, default=235)
    args = parser.parse_args()
    print(json.dumps(generated(args.seed) if args.generated else measure(args.full), indent=1))


if __name__ == "__main__":
    main()
