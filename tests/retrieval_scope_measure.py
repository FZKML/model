"""Measure retrieval's live permission hints against a generated policy_measure database.

Usage: PYTHONPATH=src:tests:tools python3 tests/retrieval_scope_measure.py DATABASE [CANDIDATES]
Only use a generated practice database. Results contain counts and matched decision digests.
"""

import argparse
import json
from pathlib import Path
import resource
import statistics
import time
import tracemalloc

import offline
from policy_measure import digest_of, percentile
from retrieval import Access
from rights_support import READER, RightsWorld
from trust_support import T1


def measure(path: Path, candidates: int) -> dict:
    world = RightsWorld(store=str(path))
    try:
        ledger = world.store.records
        identities = [row[0] for row in ledger.db.execute(
            "SELECT DISTINCT subject FROM records WHERE kind = 'source.identity' "
            "AND subject LIKE 'source:git_blob:%' ORDER BY seq LIMIT ?", (candidates,))]
        if len(identities) < 6:
            raise ValueError("synthetic history is too small")
        samples = [identities[place * len(identities) // 6] for place in range(6)]
        grants = [world.engine.decide(world.ask(ledger.head("source.identity", source), operation="retrieval"), T1)
                  for source in samples]
        access = Access(world.engine, READER, "internal_research", "organization", grants)
        asked = [*identities, *(f"synthetic:unissued:{i}" for i in range(candidates - len(identities)))]
        if not access.permitted("retrieval", asked, T1):
            raise ValueError("measurement needs a usable synthetic hint")
        elapsed, outcomes = [], []
        for _ in range(30):
            start = time.perf_counter()
            result = access.permitted("retrieval", asked, T1)
            elapsed.append((time.perf_counter() - start) * 1000)
            outcomes.append(result)
        tracemalloc.start()
        access.permitted("retrieval", asked, T1)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return {"grants": ledger.count("rights.grant"), "candidates": len(asked), "trials": len(elapsed),
                "allowed": len(outcomes[-1]), "p50_ms": round(statistics.median(elapsed), 3),
                "p95_ms": round(percentile(elapsed, 0.95), 3), "query_peak_bytes": peak,
                "rss_peak_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
                "decision_digest": digest_of(outcomes)}
    finally:
        world.close()


if __name__ == "__main__":
    offline.install()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("candidates", nargs="?", type=int, default=10_000)
    arguments = parser.parse_args()
    print(json.dumps(measure(arguments.database, arguments.candidates), sort_keys=True))
