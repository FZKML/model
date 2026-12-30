"""Clean, cold and warm builds of invented repositories, each in a process of its own.

python -m repo_index.cache_benchmark 1000 10000
"""

import argparse
import json
import random
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from . import FactCache, Index, MemorySource, build, selection
from .cache import PersistentCache

REPO = "example.invalid/synthetic/core"
STEPS = ("clean", "cold", "warm", "one_percent", "feature", "rewind")


def files(count: int, changed: bool = False) -> dict[str, str]:
    """``count`` Rust files that call each other. ``changed`` edits one file in a hundred."""
    draw, found = random.Random(3), {}
    for number in range(count):
        extra = 1000 if changed and number % 100 == 0 else 0
        rows = [
            f"/// Item {k} of part {number}.\npub fn item_{number}_{k}(x: u64) -> u64 {{\n"
            f"    crate::part{(other := draw.randrange(count))}::item_{other}_{k}(x) + {k + extra}\n}}\n"
            for k in range(4)
        ]
        if number % 10 == 0:
            rows.append('#[cfg(feature = "fast")]\npub fn fast() {}\n')
        if number % 5 == 0:
            rows.append(
                f"#[cfg(test)]\nmod tests {{\n    #[test]\n    fn reaches_{number}() {{\n"
                f"        assert_eq!(super::item_{number}_0(1), 1);\n    }}\n}}\n"
            )
        found[f"src/part{number}.rs"] = "\n".join(rows)
    found["src/lib.rs"] = "".join(f"pub mod part{number};\n" for number in range(count))
    found["Cargo.toml"] = '[package]\nname = "synth"\nversion = "0.1.0"\n[features]\nfast = []\n'
    return found


class _Timed(PersistentCache):
    read_at = 0.0

    def flush(self) -> None:
        super().flush()
        self.read_at = time.perf_counter()


class _TimedMemory(FactCache):
    read_at = 0.0

    def flush(self) -> None:
        self.read_at = time.perf_counter()


def lookup(index: Index, count: int) -> dict[str, int | float]:
    paths = [i * count // 60 for i in range(60)]
    names = [f"item_{i}_0" for i in paths]
    names += [f"synth::part{i}::item_{i}_1" for i in paths[:30]]
    names += [f"absent_{i}" for i in range(30)]
    names = list(dict.fromkeys(names))
    start = time.perf_counter()
    scalar = {name: index.find(name) for name in names}
    batch_start = time.perf_counter()
    batch = index.find_many(names)
    end = time.perf_counter()
    if batch != scalar:
        raise ValueError("symbol batch differs from the reference queries")
    return {"queries": len(names), "scalar_seconds": round(batch_start - start, 6),
            "batch_seconds": round(end - batch_start, 6),
            "matched_queries": sum(bool(rows) for rows in batch.values())}


def step(name: str, count: int, path: str) -> dict[str, Any]:
    source = MemorySource(REPO, files(count, name == "one_percent"))
    chosen = selection({"synth": ["fast"]}) if name == "feature" else None
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    start = time.perf_counter()
    cache = _TimedMemory() if name == "clean" else _Timed(
        path, access="benchmark", allowed=lambda repository, entry: True)
    index = build(source, chosen, cache)
    end = time.perf_counter()
    queries = lookup(index, count) if name == "warm" else None
    row = {
        "step": name, "files": count,
        "facts_seconds": round(cache.read_at - start, 2),
        "relink_seconds": round(end - cache.read_at, 2),
        "build_seconds": round(end - start, 2),
        "extracted": len(cache.extracted),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        "rss_before_mb": round(before / 1024),
        "index": index.digest,
    }
    if name != "clean":
        counts = cache.counts()
        hits, misses = counts["hits"], counts["misses"]
        row.update(hits=hits, misses=misses, hit_rate=round(hits / (hits + misses), 6) if hits + misses else None)
        row["disk_mb"] = round(Path(path).stat().st_size / 1e6, 1)
    if queries is not None:
        row["lookup"] = queries
    return row


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m repo_index.cache_benchmark", description=__doc__)
    parser.add_argument("sizes", nargs="*", type=int, default=[1000, 10000])
    parser.add_argument("--step", nargs=2, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.step:
        print(json.dumps(step(options.step[0], options.sizes[0], options.step[1])))
        return
    for count in options.sizes:
        with tempfile.TemporaryDirectory() as folder:
            for name in STEPS:
                done = subprocess.run(
                    [sys.executable, "-m", "repo_index.cache_benchmark", str(count),
                     "--step", name, str(Path(folder, "facts.db"))],
                    capture_output=True, text=True, check=True,
                )
                print(done.stdout, end="", flush=True)


if __name__ == "__main__":
    main()
