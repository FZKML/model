"""Run the public synthetic capstone against merged or explicitly pinned draft interfaces."""

import argparse
import resource
import sys
from pathlib import Path
from time import perf_counter_ns

from fzkml_common import canonical
from offline import install

from .replay import run_suite


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="Run a small set of positive and negative controls.")
    parser.add_argument("--draft-rehearsal", action="store_true", help="Require all three pinned draft heads in this checkout.")
    parser.add_argument("--deterministic-only", action="store_true", help="Run the same tools with zero provider calls.")
    parser.add_argument("--evidence-dir", type=Path, help="Write exact synthetic receipts and one sealed report per case.")
    parser.add_argument("--measure", action="store_true", help="Include local wall time and process high-water RSS.")
    args = parser.parse_args()
    install()
    start = perf_counter_ns()
    report = run_suite(drafts=args.draft_rehearsal, smoke=args.smoke, include_mock=not args.deterministic_only,
                       save=args.evidence_dir)
    if args.measure:
        report["local_replay"] = {
            "elapsed_ns": perf_counter_ns() - start,
            "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
        }
    sys.stdout.buffer.write(canonical(report) + b"\n")
    return int(report["disagreements"] != 0 or report["release_count"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
