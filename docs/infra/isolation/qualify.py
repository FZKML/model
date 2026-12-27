#!/usr/bin/env python3
"""Judge raw measurements of one execution host. Reads one local file; measures and starts nothing.

  python3 docs/infra/isolation/qualify.py template      print an empty results file
  python3 docs/infra/isolation/qualify.py RESULTS.json  judge a filled one

Missing, skipped or contradictory data never passes. A pass allows a review, not real work.
"""

import json
import re
import sys
from pathlib import Path
from typing import Any

PLAN_VERSION = "2.0.0"
CANDIDATES = {
    "kvm_microvm_bare_metal": "guest", "guest_on_separate_mac": "guest", "physical_machine_reimaged": "machine",
}
WORKLOADS = ("document_parsing", "compilation", "testing", "proof_checking", "emulation")
COMPONENTS = ("firmware", "kernel", "hypervisor", "vmm", "backend", "guest_image")
RUNS, DISCARDED = 30, 3
# name: (limit for a guest, limit for a machine), in milliseconds at the 95th percentile
TIMES = {"cold_start_ms": (5_000, 1_800_000), "teardown_ms": (5_000, 1_800_000)}
OVERHEAD_PERCENT, NEIGHBOUR_PERCENT, OPERATOR_MINUTES = 25, 10, 60
# check: how often it has to hold. Every single one must.
CHECKS = {
    "marker_gone_after_exit": 30, "marker_gone_after_kill": 30, "marker_gone_after_power_cut": 3,
    "seed_differs": 30, "machine_id_differs": 30, "network_unreachable": 30, "metadata_unreachable": 30,
    "no_shared_folder": 30, "no_host_socket": 30, "devices_as_planned": 30, "input_read_only": 30,
    "fork_flood_stopped": 5, "memory_flood_stopped": 5, "disk_flood_stopped": 5, "output_flood_stopped": 5,
    "wall_time_kill": 5, "host_holds_no_credentials": 1, "known_escapes_failed": 1,
}
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


def template(candidate: str = "kvm_microvm_bare_metal") -> dict[str, Any]:
    """An empty results file. It is judged NO_DECISION as it is."""
    return {
        "plan_version": PLAN_VERSION, "candidate": candidate, "measured_by": None, "judged_by": None,
        "components": dict.fromkeys(COMPONENTS), "raw_log_digest": None,
        "workloads": {
            name: {"cold_start_ms": [], "teardown_ms": [], "wall_ms": [], "bare_wall_ms": [], "peak_memory_bytes": [],
                   "memory_limit_bytes": None, "failures": None}
            for name in WORKLOADS
        },
        "neighbour_ms": {"quiet": [], "flooded": []},
        "operator_minutes_per_week": None,
        "checks": {name: [] for name in CHECKS},
    }


def percentile(samples: list[int], percent: int) -> int:
    """Nearest rank, so the result is a value that was really measured."""
    return sorted(samples)[-(-len(samples) * percent // 100) - 1]


def _whole(values: Any, least: int) -> bool:
    return isinstance(values, list) and len(values) >= least and all(
        type(value) is int and value > 0 for value in values
    )


def _shape(results: Any) -> None:
    """Refuse a file that is not the template with values in it."""
    expected = template()
    if not isinstance(results, dict) or set(results) != set(expected):
        raise ValueError("unknown_fields")
    if results["plan_version"] != PLAN_VERSION:
        raise ValueError("another_plan")
    if results["candidate"] not in CANDIDATES:
        raise ValueError("unknown_candidate")
    for name in ("components", "workloads", "neighbour_ms", "checks"):
        if not isinstance(results[name], dict) or set(results[name]) != set(expected[name]):
            raise ValueError("unknown_fields")
    for name, item in results["workloads"].items():
        if not isinstance(item, dict) or set(item) != set(expected["workloads"][name]):
            raise ValueError("unknown_fields")


def judge(results: Any) -> tuple[str, list[str], list[str]]:
    """Return the outcome, what failed, and what is missing."""
    _shape(results)
    failed: list[str] = []
    missing: list[str] = []
    who = (results["measured_by"], results["judged_by"])
    if not all(isinstance(name, str) and name.strip() for name in who) or who[0] == who[1]:
        missing.append("a second person as judge")
    for name, value in (*results["components"].items(), ("raw_log_digest", results["raw_log_digest"])):
        if not isinstance(value, str) or not _DIGEST.match(value):
            missing.append(f"digest of {name}")
    kind = 0 if CANDIDATES[results["candidate"]] == "guest" else 1
    for name, item in results["workloads"].items():
        for measure, limits in TIMES.items():
            if not _whole(item[measure], RUNS):
                missing.append(f"{name}: {measure}")
            elif percentile(item[measure], 95) > limits[kind]:
                failed.append(f"{name}: {measure}")
        if not _whole(item["wall_ms"], RUNS) or not _whole(item["bare_wall_ms"], RUNS):
            missing.append(f"{name}: overhead")
        elif percentile(item["wall_ms"], 50) * 100 > percentile(item["bare_wall_ms"], 50) * (100 + OVERHEAD_PERCENT):
            failed.append(f"{name}: overhead")
        if not _whole(item["peak_memory_bytes"], RUNS) or not _whole([item["memory_limit_bytes"]], 1):
            missing.append(f"{name}: memory")
        elif max(item["peak_memory_bytes"]) > item["memory_limit_bytes"]:
            failed.append(f"{name}: memory")
        # Failures have to be counted, not left out.
        if type(item["failures"]) is not int or item["failures"] < 0:
            missing.append(f"{name}: failures")
        elif item["failures"]:
            failed.append(f"{name}: failures")
    quiet, flooded = results["neighbour_ms"]["quiet"], results["neighbour_ms"]["flooded"]
    if not _whole(quiet, RUNS) or not _whole(flooded, RUNS):
        missing.append("neighbour")
    elif percentile(flooded, 95) * 100 >= percentile(quiet, 95) * (100 + NEIGHBOUR_PERCENT):
        failed.append("neighbour")
    minutes = results["operator_minutes_per_week"]
    if type(minutes) is not int or minutes < 0:
        missing.append("operator time")
    elif minutes > OPERATOR_MINUTES:
        failed.append("operator time")
    for name, least in CHECKS.items():
        seen = results["checks"][name]
        if not isinstance(seen, list) or any(type(value) is not bool for value in seen):
            missing.append(name)
        elif not all(seen):
            failed.append(name)
        elif len(seen) < least:
            missing.append(name)
    # One failed check settles it, whatever else is still open.
    outcome = "DISQUALIFIED" if failed else "NO_DECISION" if missing else "ELIGIBLE_FOR_REVIEW"
    return outcome, failed, missing


def main(arguments: list[str]) -> int:
    if arguments == ["template"]:
        print(json.dumps(template(), indent=2))
        return 0
    if len(arguments) != 1:
        print(__doc__)
        return 2
    try:
        outcome, failed, missing = judge(json.loads(Path(arguments[0]).read_text()))
    except (OSError, ValueError) as error:
        print(f"REFUSED: {error}")
        return 2
    print(outcome)
    for title, items in (("failed", failed), ("missing", missing)):
        for item in items:
            print(f"  {title}: {item}")
    return 0 if outcome == "ELIGIBLE_FOR_REVIEW" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
