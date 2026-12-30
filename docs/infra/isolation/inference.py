#!/usr/bin/env python3
"""Assess recorded native inference evidence against an isolation packet. Runs no workload."""

import argparse
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from qualify import CANDIDATES, RUNS, STAGES, VALID_DAYS, _digest, _once, _same_fields, _time, judge, percentile

VERSION = "1.0.0"
_MODES = ("cpu", "gpu")
_SAMPLES = ("cold_ms", "warm_ms", "ram_peak_bytes", "accelerator_peak_bytes")
_MAX_BYTES = 2 << 20


def template() -> dict[str, Any]:
    return {
        "version": VERSION, "synthetic": None, "isolation_packet": None, "machine": None,
        "observed_at": None, "reviewed_at": None, "execution": None, "device_mode": None,
        "runtime": {"image": None, "dependencies": None, "host_kernel": None, "execution_kernel": None,
                    "driver": None, "accelerator": None},
        "workload": {"build": None, "inputs": None, "context_tokens": None, "sequences": None, "batch_tokens": None},
        "limits": {"ram_bytes": None, "ram_reserve_bytes": None, "accelerator_bytes": None,
                   "accelerator_reserve_bytes": None, "cold_ms": None, "warm_ms": None},
        "samples": {**{field: [] for field in _SAMPLES}, "observed_devices": [], "failed": None},
        "checks": {"reviewed_dedicated_accelerator": None, "native_inference": None, "runtime_compatible": None},
        "review": {"id": None, "controller": None, "raw_log_digest": None, "reviewed_log_digest": None},
    }


def _int(value: Any, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _packet_digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _read(data: bytes) -> dict[str, Any]:
    if len(data) > _MAX_BYTES:
        raise ValueError("packet_too_large")
    item = json.loads(data, object_pairs_hook=_once)
    if not isinstance(item, dict):
        raise ValueError("invalid_packet")
    return item


def assess(packet: dict[str, Any], isolation_data: bytes, now: str) -> dict[str, Any]:
    """Use the original isolation judge, then check one exact native CPU or GPU workload cell."""
    _same_fields(packet, template())
    if packet["version"] != VERSION:
        raise ValueError("another_plan")
    isolation = _read(isolation_data)
    outcome, _, _ = judge(isolation, now)
    when = _time(now)
    assert when is not None  # The isolation judge has validated it.
    failed: set[str] = set()
    missing: set[str] = set()

    def recorded(value: Any, field: str) -> None:
        if value is False:
            failed.add(field)
        elif value is not True:
            missing.add(field)

    if outcome == "DISQUALIFIED":
        failed.add("isolation_disqualified")
    elif outcome != "ELIGIBLE_FOR_REVIEW":
        missing.add("isolation_unassessed")
    if packet["isolation_packet"] != _packet_digest(isolation_data):
        missing.add("isolation_packet_mismatch")
    boundary = CANDIDATES[isolation["candidate"]]
    if packet["execution"] != boundary:
        missing.add("boundary_mismatch")
    last_stage = isolation["stages"][STAGES[-1]]
    if not _digest(packet["machine"]) or packet["machine"] != last_stage["machine"]:
        missing.add("machine_mismatch")
    observed, reviewed = _time(packet["observed_at"]), _time(packet["reviewed_at"])
    isolation_reviewed = _time(isolation["judged_at"])
    if not (isolation_reviewed and observed and reviewed and isolation_reviewed <= observed <= reviewed <= when):
        missing.add("measurement_times")
    elif when - observed > timedelta(days=VALID_DAYS):
        missing.add("measurement_expired")
    if type(packet["synthetic"]) is not bool:
        missing.add("evidence_basis")

    mode, runtime = packet["device_mode"], packet["runtime"]
    if mode not in _MODES:
        missing.add("device_mode")
    if any(not _digest(runtime[field]) for field in ("image", "dependencies", "host_kernel", "execution_kernel")):
        missing.add("runtime_identity")
    if (runtime["host_kernel"] != last_stage["components"]["kernel"]
            or boundary == "machine" and runtime["host_kernel"] != runtime["execution_kernel"]):
        missing.add("kernel_mismatch")
    if mode == "gpu":
        if not _digest(runtime["driver"]) or not _digest(runtime["accelerator"]):
            missing.add("accelerator_identity")
        if boundary != "machine":
            failed.add("accelerator_boundary_unsupported")
        else:
            recorded(packet["checks"]["reviewed_dedicated_accelerator"], "dedicated_accelerator")
    elif mode == "cpu" and (runtime["driver"] is not None or runtime["accelerator"] is not None):
        failed.add("unexpected_accelerator")
    recorded(packet["checks"]["native_inference"], "native_inference")
    recorded(packet["checks"]["runtime_compatible"], "runtime_compatibility")

    review = packet["review"]
    measurer = isolation["people"]["measurer"]
    judge_ = isolation["people"]["judge"]
    for key in ("id", "controller"):
        value = review[key]
        if (not isinstance(value, str) or not value.strip() or value != judge_[key]
                or (isinstance(measurer[key], str) and value.strip().casefold() == measurer[key].strip().casefold())):
            missing.add("independent_reviewer")
    if not _digest(review["raw_log_digest"]) or review["reviewed_log_digest"] != review["raw_log_digest"]:
        missing.add("reviewed_measurement_log")

    workload = packet["workload"]
    if not all(_digest(workload[key]) for key in ("build", "inputs")):
        missing.add("workload_identity")
    if not all(_int(workload[key], 1) for key in ("context_tokens", "sequences", "batch_tokens")):
        missing.add("workload_cell")
    limits, samples = packet["limits"], packet["samples"]
    metrics = dict.fromkeys(_SAMPLES)
    for key in _SAMPLES:
        series = samples[key]
        minimum = 0 if key == "accelerator_peak_bytes" and mode == "cpu" else 1
        if not isinstance(series, list) or len(series) != RUNS or not all(_int(value, minimum) for value in series):
            missing.add(f"samples_{key}")
        else:
            metrics[key] = max(series) if key.endswith("bytes") else percentile(series, 95)
    observed_devices = samples["observed_devices"]
    if not isinstance(observed_devices, list) or len(observed_devices) != RUNS or not all(x in _MODES for x in observed_devices):
        missing.add("device_samples")
    elif any(device != mode for device in observed_devices):
        failed.add("unexpected_execution_device")
    if not _int(samples["failed"]):
        missing.add("failed_sample_count")
    elif samples["failed"]:
        failed.add("failed_sample")
    for key in ("cold_ms", "warm_ms"):
        if not _int(limits[key], 1):
            missing.add(f"limit_{key}")
        elif metrics[key] is not None and metrics[key] > limits[key]:
            failed.add(f"limit_{key}")
    for key in ("ram", "accelerator"):
        total, reserve = limits[f"{key}_bytes"], limits[f"{key}_reserve_bytes"]
        peak = metrics[f"{key}_peak_bytes"]
        minimum = 1 if key == "ram" or mode == "gpu" else 0
        if not _int(total, minimum) or not _int(reserve, minimum) or reserve > total:
            missing.add(f"{key}_budget")
        elif peak is not None and peak > total - reserve:
            failed.add(f"{key}_exhausted")
        if key == "accelerator" and mode == "cpu" and peak not in (0, None):
            failed.add("unexpected_accelerator_use")

    synthetic_identity = any(
        isinstance(value, str) and value.strip().casefold().startswith(("synthetic:", "synthetic-", "practice:"))
        for person in (review, judge_, measurer) for value in (person["id"], person["controller"])
    )
    status = "DISQUALIFIED" if failed else "NO_DECISION" if missing else (
        "REHEARSAL_ONLY" if packet["synthetic"] or synthetic_identity else "ELIGIBLE_FOR_REVIEW"
    )
    return {
        "version": VERSION, "status": status, "authorizes_run": False,
        "isolation_packet": _packet_digest(isolation_data), "assessment": _packet_digest(
            json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()
        ), "failures": sorted(failed), "missing": sorted(missing), "metrics": metrics,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", help="template, or the path to the inference packet")
    parser.add_argument("isolation", nargs="?", help="path to the reviewed isolation packet")
    parser.add_argument("--at", default=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    args = parser.parse_args()
    if args.packet == "template" and args.isolation is None:
        print(json.dumps(template(), indent=2))
        return
    if args.isolation is None:
        parser.error("assessment requires both packets")
    try:
        with Path(args.packet).open("rb") as packet, Path(args.isolation).open("rb") as isolation:
            result = assess(_read(packet.read(_MAX_BYTES + 1)), isolation.read(_MAX_BYTES + 1), args.at)
    except (OSError, ValueError, RecursionError, TypeError):
        parser.exit(2, "invalid qualification input\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
