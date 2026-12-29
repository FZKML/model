"""Time and memory of search with the index and without it, each part on its own.

python -m retrieval.speed 1000 10000 50000

Every line comes from its own process, so that peak memory belongs to one way of searching. The
passages are those of ``benchmark``. Permission checks use its stand-in for the rights engine, so
their time here says nothing about the real engine (#164, #165). Run nothing else at the same time.
"""

import argparse
import gc
import json
import random
import resource
import subprocess
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fzkml_common import Record

from .benchmark import _KINDS, _NOUNS, _VERBS, NOW, Desk, Grants, World, _word
from .service import Query, Service

TRIALS = 30


@dataclass
class _Timed(Service):
    spent: dict[str, float] = field(default_factory=dict)

    def _search(self, *given: Any) -> Any:
        start = time.perf_counter()
        try:
            return super()._search(*given)
        finally:
            self.spent["ranking"] = time.perf_counter() - start

    def _pack(self, *given: Any) -> Record:
        start = time.perf_counter()
        try:
            return super()._pack(*given)
        finally:
            self.spent["packing"] = time.perf_counter() - start


class _Watched(Grants):
    spent = 0.0

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        start = time.perf_counter()
        try:
            return super().permitted(operation, identities, now)
        finally:
            self.spent += time.perf_counter() - start


def questions(world: World, seed: int) -> dict[str, list[str]]:
    """Rare: one function out of all. Common: words in a large share of passages. Absent: in none."""
    draw = random.Random(seed)
    places = [text for (_, at), files in world.files.items() if at == "r1" for text in files.values()]
    names = sorted({line.split("(")[0][7:] for text in places for line in text.split("\n") if line.startswith("pub fn ")})
    rules = [line.split()[1] for text in places for line in text.split("\n") if line.startswith("Every ")]
    common = [f"{verb} {kind} {noun}" for verb in _VERBS for kind in _KINDS for noun in _NOUNS]
    return {
        "rare": draw.sample(rules, min(TRIALS, len(rules))),
        "name": [f"Where is {name} defined?" for name in draw.sample(names, TRIALS)],
        "common": draw.sample(common, TRIALS),
        "absent": [f"{_word(draw)} {_word(draw)}" for _ in range(TRIALS)],
    }


def measure(passages: int, indexed: bool, seed: int = 7) -> dict[str, Any]:
    world = World(round(passages / 1.0505), seed)
    start_build = time.perf_counter()
    desk = Desk(world, "r1")
    built = time.perf_counter() - start_build
    if not indexed:
        desk.corpus.words.size = 1 << 60  # As it was: every word count stays.
    before = _memory()
    service = _Timed(desk.corpus, desk.service.refs, desk.service.actor, indexed=indexed)
    access = _Watched(desk.access.allowed)
    pins = {name: source.commit for name, source in desk.sources.items()}

    def ask(text: str) -> dict[str, float]:
        access.spent, service.spent = 0.0, {}
        start = time.perf_counter()
        service.retrieve(access, Query(text, pins), NOW)
        return service.spent | {"permissions": access.spent, "whole": time.perf_counter() - start}

    cold = ask("What must happen first?")
    rows = {}
    elapsed = queries = 0
    for kind, texts in questions(world, seed).items():
        first, again = [ask(text) for text in texts], [ask(text) for text in texts]
        queries += len(first) + len(again)
        elapsed += sum(row["whole"] for row in (*first, *again))
        rows[kind] = {
            "trials": len(texts),
            **{part: _spread([row[part] for row in first]) for part in ("ranking", "permissions", "packing", "whole")},
            "cache_lookup": _spread([row["ranking"] for row in again]),
        }
    gone = sorted(access.allowed)[len(access.allowed) // 2]
    access.withdraw(gone)
    withdrawn = ask("What must happen after a withdrawal?")
    return {
        "passages": len(desk.corpus.chunks),
        "indexed": indexed,
        "construct_corpus_ms": _ms(built),
        "queries_per_second": round(queries / elapsed, 3),
        "cold_ranking_ms": _ms(cold["ranking"]),
        "ranking_after_withdrawal_ms": _ms(withdrawn["ranking"]),
        "questions_ms": rows,
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
        "rss_added_by_questions_mb": _memory() - before,
        "kept": service.kept(),
    }


def _memory() -> int:
    """What this process holds now. Linux only."""
    gc.collect()
    pages = int(Path("/proc/self/statm").read_text().split()[1])
    return pages * resource.getpagesize() >> 20


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 3)


def _spread(seconds: list[float]) -> dict[str, float]:
    order = sorted(seconds)
    return {
        "median": _ms(order[len(order) // 2]),
        "p95": _ms(order[-(-len(order) * 95 // 100) - 1]),
        "p99": _ms(order[-(-len(order) * 99 // 100) - 1]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m retrieval.speed", description=__doc__)
    parser.add_argument("sizes", nargs="*", type=int, default=[1000, 10_000])
    parser.add_argument("--only", choices=("scan", "index"), help="measure in this process")
    options = parser.parse_args()
    for size in options.sizes:
        if options.only:
            print(json.dumps(measure(size, options.only == "index")), flush=True)
            continue
        for way in ("scan", "index"):
            subprocess.run([sys.executable, "-m", "retrieval.speed", str(size), "--only", way], check=True)


if __name__ == "__main__":
    main()
