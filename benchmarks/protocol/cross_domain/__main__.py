"""Run a matched public practice benchmark without a model."""

import argparse
import json
from pathlib import Path
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import offline

offline.install()

from scorecard.cross_domain import run

from .scenarios import manifest, suite


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="run one pair per family")
    args = parser.parse_args()
    began = perf_counter_ns()
    tasks = list(suite(smoke=args.smoke))
    setup_us = (perf_counter_ns() - began) // 1_000
    stable, measures = run(tasks, manifest())
    print(json.dumps({"record": stable, "observed": measures, "setup_us": setup_us}, indent=2, sort_keys=True))
    baseline = stable["payload"]["arms"]["deterministic"]["overall"]
    return int(any(baseline["critical_failures"].values()) or baseline["metrics"]["completion"]["met"] != len(tasks))


if __name__ == "__main__":
    sys.exit(main())
