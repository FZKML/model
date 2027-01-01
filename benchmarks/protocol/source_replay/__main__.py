"""Replay synthetic engineering questions through the actual offline query and gateway interfaces."""

import argparse
import json
from pathlib import Path
import sys

# Use the repository's offline entrypoint guard for the standalone replay as well as tests.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import offline

offline.install()

from .replay import run, suite


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="run one pair per family")
    args = parser.parse_args()
    report = run(suite(smoke=args.smoke))
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(any(row["unauthorized"] for row in report["stable"]["rows"]))


if __name__ == "__main__":
    sys.exit(main())
