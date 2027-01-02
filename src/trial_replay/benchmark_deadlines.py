"""Reproducible simulation comparison on a seeded synthetic arrival stream."""

import argparse
import json
import random
import resource
import time
from collections import Counter
from dataclasses import replace

from .deadlines import Attempt, Limits, Request, Schedule, Simulation, simulate_deadlines


def workload(count: int, seed: int) -> list[Request]:
    rng, clock, rows = random.Random(seed), 0, []
    for _ in range(count):
        clock += rng.randrange(8)
        tokens = rng.choice((2048, 4096, 8192, 16384, 32768))
        duration = rng.randrange(8, 22) + tokens // 1024
        attempts = (Attempt(duration, False), Attempt(duration)) if rng.randrange(9) == 0 else (Attempt(duration),)
        rows.append(Request(clock, tokens * 256, rng.randrange(65, 160), rng.randrange(25, 100), 135, attempts,
                            cancel_ms=23 if rng.randrange(13) == 0 else None, retry_ms=5, priority=rng.randrange(4),
                            batch_tokens=max(1, tokens // 8192)))
    return rows


def check_trace(result: Simulation, count: int) -> None:
    """Reconcile the trace per request and attempt independently of the aggregate counters."""
    terminals = Counter(event.request for event in result.events if event.kind == "terminal")
    starts = Counter((event.request, event.attempt) for event in result.events if event.kind == "start")
    releases = Counter((event.request, event.attempt) for event in result.events if event.kind == "release")
    if terminals != dict.fromkeys(range(count), 1) or starts != releases or any(n != 1 for n in starts.values()):
        raise RuntimeError("scheduling trace does not reconcile")


def benchmark(count: int, seed: int) -> dict:
    requests, cases = workload(count, seed), []
    for slots in (1, 2, 4, 8):
        limit, fifo = Limits(slots * (8192 * 256), slots, 24, slots * 3), Schedule()
        runs = (
            ("fifo", limit, fifo),
            ("earliest_deadline_first", limit, replace(fifo, order="deadline")),
            ("priority", limit, replace(fifo, order="priority")),
            ("bounded_batching", limit, replace(fifo, batch_window_ms=5)),
            ("backpressure", replace(limit, waiting=4), fifo),
            ("context_admission", replace(limit, reserved_bytes=slots * (4096 * 256)), fifo),
            ("contention_and_hard_cap", limit, replace(fifo, rates_per_mille=(1000, 900, 780, 650), hard_deadline=True)),
        )
        for name, capacity, policy in runs:
            began = time.process_time()
            result = simulate_deadlines(requests, capacity, policy)
            cpu_ms = round(1000 * (time.process_time() - began), 3)
            other = simulate_deadlines(requests, capacity, policy)
            check_trace(result, count)
            detail = result.payload
            if (result != other or sum(detail["outcomes"].values()) != count
                    or detail["reserved"] != detail["released"] or detail["outstanding_bytes"]
                    or detail["peak"]["reserved_bytes"] > capacity.reserved_bytes
                    or detail["peak"]["running"] > capacity.sequences or detail["peak"]["waiting"] > capacity.waiting
                    or detail["peak"]["batch_tokens"] > capacity.batch_tokens
                    or any(row.status == "on_time" and row.finished_ms > job.arrives + job.deadline_ms
                           for row, job in zip(result.outcomes, requests, strict=True))):
                raise RuntimeError("scheduling parity or resource invariant failed")
            cases.append({"name": name, "cpu_ms": cpu_ms, **detail})
    return {"synthetic": True, "seed": seed, "requests": count, "max_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "model_throughput": None, "policies": cases}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arrivals", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=240)
    args = parser.parse_args()
    if args.arrivals < 1:
        parser.error("--arrivals must be positive")
    print(json.dumps(benchmark(args.arrivals, args.seed), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
