"""Invented hosts and builds, and a command that times the planner and the queue.

  python3 tests/capacity_support.py plan      print one report
  python3 tests/capacity_support.py bench     time planning and 10,000 simulated arrivals
"""

import argparse
import json
import random
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    ROOT = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(ROOT / name) for name in ("tools", "src", "tests")]
    import offline

    offline.install()

from fzkml_common import Record, canonical
from observability import Job, Rules, describe, plan_capacity, request_bytes, simulate
from observability.capacity import HOST, LAYOUT
from support import digest
from trust_support import LATER, T0, T1

WHEN: dict[str, Any] = {"created_at": T0, "policy_epoch": 0}
UNKNOWN = {"value": None, "basis": "missing"}
SMALL = {"kind": "attention", "layers": 2, "kv_heads": 4, "head_dim": 8, "window": None, "window_known": True}
MIXED = [
    {"kind": "attention", "layers": 1, "kv_heads": 4, "head_dim": 8, "window": 1024, "window_known": True},
    {"kind": "state", "layers": 3, "bytes_per_sequence": {"value": 10_000, "basis": "stated"}},
]


def cell(value: int, basis: str = "estimated") -> dict[str, Any]:
    return {"value": value, "basis": basis}


def host(**changes: Any) -> Record:
    return describe(HOST, "synthetic", {
        "synthetic": True, "memory": "separate", "ram_bytes": cell(10_000_000), "accelerator_bytes": cell(4_000_000),
        "reserved": {"ram_bytes": cell(1_000_000), "accelerator_bytes": cell(100_000)}, "headroom_percent": 10, "expires_at": LATER, **changes,
    }, **WHEN)


def unified(**changes: Any) -> Record:
    reserved = {"ram_bytes": cell(1_000_000), "accelerator_bytes": cell(0)}
    return host(**{"memory": "unified", "accelerator_bytes": cell(6_000_000), "reserved": reserved, **changes})


def layout(**changes: Any) -> Record:
    return describe(LAYOUT, "synthetic", {
        "synthetic": True, "build": digest("1"), "runtime": digest("2"), "precision": "q4_0", "placement": "accelerator", "context_tokens": 32768,
        "weights_bytes": cell(1_000_000), "mapped_bytes": cell(1_000_000),
        "runtime_bytes": {"ram_bytes": cell(50_000), "accelerator_bytes": cell(100_000)},
        "temporary_bytes": {"ram_bytes": cell(200_000), "accelerator_bytes": cell(0)}, "activation_bytes_per_token": cell(100),
        "cache": cache(SMALL), **changes,
    }, **WHEN)


def cache(*groups: dict[str, Any], step: int = 256, elements: int = 1, size: int = 2) -> dict[str, Any]:
    return {"block_tokens": step, "row_block": {"elements": elements, "bytes": size}, "groups": list(groups)}


def mixed(**changes: Any) -> Record:
    return layout(cache=cache(*MIXED, elements=32, size=34), **changes)


def report(machine: Record, *builds: Record, **options: Any) -> Record:
    return plan_capacity(machine, builds or (layout(),), **{"now": T1, "policy_epoch": 0, **options})


def arrivals(count: int, seed: int = 7) -> list[Job]:
    """Requests with every kind of ending, always the same for one seed."""
    rng, build, clock, jobs = random.Random(seed), layout(), 0, []
    sizes = {tokens: request_bytes(build, tokens, 256) for tokens in (256, 1024, 4096, 16384)}
    for _ in range(count):
        clock += rng.randint(0, 600)
        jobs.append(Job(
            clock, sizes[rng.choice((256, 256, 1024, 1024, 4096, 16384))], rng.randint(50, 3000), rng.randint(0, 8000), rng.choice((2500, 60_000)),
            rng.randint(0, 6000) if rng.random() < 0.1 else None,
        ))
    return jobs


RULES = Rules(limit_bytes=3_000_000, most_running=4, most_waiting=8)


def bench() -> dict[str, Any]:
    machine, builds, times = host(), [layout(precision=name) for name in ("f16", "q8_0", "q4_0")], []
    for _ in range(100):
        start = time.perf_counter()
        report(machine, *builds)
        times.append(time.perf_counter() - start)
    jobs = arrivals(10_000)
    start = time.perf_counter()
    found = simulate(jobs, RULES, now=T1, policy_epoch=0)["payload"]
    queue_seconds = time.perf_counter() - start
    peaks = []
    for work in (lambda: report(machine, *builds), lambda: simulate(jobs, RULES, now=T1, policy_epoch=0)):
        tracemalloc.start()
        work()
        peaks.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
    times.sort()
    return {
        "measured": {
            "planning_milliseconds": {"runs": 100, "builds": 3, "combinations": 72, "median": round(times[49] * 1000, 1), "p95": round(times[94] * 1000, 1)},
            "planning_peak_python_bytes": peaks[0], "simulation_seconds_for_10000": round(queue_seconds, 2), "simulation_peak_python_bytes": peaks[1],
        },
        "simulated": {name: found[name] for name in ("outcomes", "queue_delay_ms", "peak")},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("plan", "bench"))
    if parser.parse_args().what == "plan":
        sys.stdout.write(canonical(report(host(), layout(), layout(precision=None))).decode() + "\n")
    else:
        print(json.dumps(bench(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
