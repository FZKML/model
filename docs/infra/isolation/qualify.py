#!/usr/bin/env python3
"""Judge raw measurements of one execution host. Reads one local file; measures and starts nothing.

  python3 docs/infra/isolation/qualify.py template      print an empty results file
  python3 docs/infra/isolation/qualify.py RESULTS.json  judge a filled one as of now
  python3 docs/infra/isolation/qualify.py RESULTS.json 2030-01-31T00:00:00Z   the same, as of that time

Missing, skipped, old or contradictory data never passes. A pass allows a review, not real work.
"""

import hashlib
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

PLAN_VERSION = "3.0.0"
CANDIDATES = {
    "kvm_microvm_bare_metal": "guest", "guest_on_separate_mac": "guest", "physical_machine_reimaged": "machine",
}
# candidate: (processor architectures, operating system of the host). A virtual host is another candidate.
HOSTS = {
    "kvm_microvm_bare_metal": (("x86_64", "arm64"), "linux"), "guest_on_separate_mac": (("arm64",), "macos"),
    "physical_machine_reimaged": (("x86_64", "arm64"), "linux"),
}
STAGES = ("record", "timing", "leftovers", "hostile")
VALID_DAYS = 90
INTERESTS = (
    "built_backend", "built_worker", "chose_host", "measured", "paid_by_supplier", "supplies_host", "supplies_vmm",
)
"""What stops a person from judging. An empty list says that none applies; no list says nothing."""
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
_TIME = "%Y-%m-%dT%H:%M:%SZ"
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


def template(candidate: str = "kvm_microvm_bare_metal") -> dict[str, Any]:
    """An empty results file. It is judged NO_DECISION as it is."""
    return {
        "plan_version": PLAN_VERSION, "candidate": candidate,
        "host": {"architecture": None, "system": None, "virtualization": None},
        # Recorded again at the start of every stage, so that a changed or exchanged machine shows.
        "stages": {
            name: {"machine": None, "components": dict.fromkeys(COMPONENTS), "started_at": None, "ended_at": None}
            for name in STAGES
        },
        "people": {
            "measurer": {"id": None, "controller": None, "interests": None},
            "judge": {"id": None, "controller": None, "interests": None},
        },
        "raw_log_digest": None, "judged_log_digest": None, "judged_at": None,
        "workloads": {
            name: {"input_digest": None, "cold_start_ms": [], "teardown_ms": [], "wall_ms": [], "bare_wall_ms": [], "peak_memory_bytes": [],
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
    _same_fields(results, expected)


def _same_fields(value: Any, expected: Any) -> None:
    if isinstance(expected, dict):
        if not isinstance(value, dict) or set(value) != set(expected):
            raise ValueError("unknown_fields")
        for name, inner in expected.items():
            _same_fields(value[name], inner)


def _time(value: Any) -> datetime | None:
    try:
        found = datetime.strptime(value, _TIME).replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None
    return found if found.strftime(_TIME) == value else None


def _digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST.match(value) is not None


def _person(value: dict[str, Any]) -> bool:
    return all(isinstance(value[name], str) and value[name].strip() for name in ("id", "controller")) and (
        isinstance(value["interests"], list) and all(item in INTERESTS for item in value["interests"])
    )


def _people(results: dict[str, Any]) -> list[str]:
    """Why these two people do not settle anything between them."""
    measurer, judge_ = results["people"]["measurer"], results["people"]["judge"]
    open_ = [f"{name}: id, controller and interests" for name, person in results["people"].items() if not _person(person)]
    if open_:
        return open_
    alike = {name: measurer[name].strip().casefold() == judge_[name].strip().casefold() for name in ("id", "controller")}
    if any(alike.values()):
        open_.append("a judge from outside the measurer's control")
    if judge_["interests"]:
        open_.append("a judge without a conflict of interest: " + ", ".join(sorted(set(judge_["interests"]))))
    if not _digest(results["raw_log_digest"]):
        open_.append("digest of raw_log_digest")
    elif results["judged_log_digest"] != results["raw_log_digest"]:
        open_.append("a judge who read this raw log")
    return open_


def _identity(results: dict[str, Any]) -> list[str]:
    """Whether every stage ran on one machine that did not change, and on the kind that was named."""
    open_ = []
    architectures, system = HOSTS[results["candidate"]]
    host = results["host"]
    if host["architecture"] not in architectures or host["system"] != system or host["virtualization"] != "none":
        open_.append("a host that is the named candidate")
    absent = ("hypervisor", "vmm") if CANDIDATES[results["candidate"]] == "machine" else ()
    stages = results["stages"]
    for name in COMPONENTS:
        seen = [stage["components"][name] for stage in stages.values()]
        if not all(value == "none" if name in absent else _digest(value) for value in seen):
            open_.append(f"digest of {name}")
        elif len(set(seen)) != 1:
            open_.append(f"one {name} in every stage")
    machines = [stage["machine"] for stage in stages.values()]
    if not all(map(_digest, machines)):
        open_.append("digest of machine")
    elif len(set(machines)) != 1:
        open_.append("one machine in every stage")
    # One file cannot be two parts. Only a Mac hides its monitor inside the system.
    parts = {name: value for name, value in stages[STAGES[0]]["components"].items() if name not in absent}
    if system == "macos":
        parts.pop("vmm")
    if len({str(value) for value in parts.values()}) != len(parts) and all(map(_digest, parts.values())):
        open_.append("a digest of its own for each component")
    return open_


def _dates(results: dict[str, Any], now: datetime) -> list[str]:
    """Whether the stages follow each other, and everything is still recent."""
    times = [_time(stage[name]) for stage in results["stages"].values() for name in ("started_at", "ended_at")]
    times.append(_time(results["judged_at"]))
    known = [value for value in times if value is not None]
    if len(known) != len(times):
        return ["times of every stage and of the judgement"]
    if known != sorted(known) or known[-1] > now:
        return ["stages that follow each other and end before now"]
    # From the first measurement, because every later one builds on it.
    return ["measurements from the last {} days".format(VALID_DAYS)] if now - known[0] > timedelta(days=VALID_DAYS) else []


def judge(results: Any, now: str) -> tuple[str, list[str], list[str]]:
    """Return the outcome at ``now``, what failed, and what is missing or contradictory."""
    _shape(results)
    moment = _time(now)
    if moment is None:
        raise ValueError("unknown_time")
    failed: list[str] = []
    missing = [*_people(results), *_identity(results), *_dates(results, moment)]
    kind = 0 if CANDIDATES[results["candidate"]] == "guest" else 1
    for name, item in results["workloads"].items():
        if not _digest(item["input_digest"]):
            missing.append(f"{name}: digest of input")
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


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("a field appears twice")
    return dict(pairs)


def main(arguments: list[str]) -> int:
    if arguments == ["template"]:
        print(json.dumps(template(), indent=2))
        return 0
    if len(arguments) not in (1, 2):
        print(__doc__)
        return 2
    try:
        data = Path(arguments[0]).read_bytes()
        now = arguments[1] if len(arguments) == 2 else datetime.now(UTC).strftime(_TIME)
        outcome, failed, missing = judge(json.loads(data, object_pairs_hook=_once), now)
    except (OSError, ValueError, RecursionError) as error:
        print(f"REFUSED: {error}")
        return 2
    print(outcome)
    # A review has to name this file and this moment. Later the same file may be too old.
    print(f"  results: sha256:{hashlib.sha256(data).hexdigest()}\n  as of: {now}")
    for title, items in (("failed", failed), ("missing", missing)):
        for item in items:
            print(f"  {title}: {item}")
    return 0 if outcome == "ELIGIBLE_FOR_REVIEW" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
