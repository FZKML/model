"""Preserve a blinded plan, record one synthetic federation attempt, or compare saved runs."""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import re
import resource
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, loads, parse_time, payload_digest, sha256

from experiments import federated

from .delta import _check_run, check_protocol, compare
from .manifest import check
from .observe import observe
from .rehearse import REPOSITORY, _now, _text, protocol

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = "federation_report"
_ARTIFACT = "report.json"
_MAX_BYTES = 1 << 20
_LOCK_LINE = re.compile(r"([a-z0-9-]+)==([^\s;]+)")
_WHEEL_HASH = re.compile(r"--hash=(sha256:[0-9a-f]{64})")
_WORKER = """import sys
sys.path.insert(0, sys.argv[1])
from fzkml_common import canonical
from experiments.federated import report
sys.stdout.buffer.write(canonical(report(sys.argv[2])))
"""


def _receipts(lock: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Keep the lock's distribution candidates and fingerprint the installed files separately."""
    dependencies, files = [], []
    known = True
    locked_name = version = None
    for line in lock.read_text().splitlines():
        if started := _LOCK_LINE.match(line):
            locked_name, version = started.groups()
            try:
                package = metadata.distribution(locked_name)
            except metadata.PackageNotFoundError:
                if "; " not in line:
                    known = False
                locked_name = None
                continue
            base = package.locate_file("").resolve()
            hashes = []
            if package.files is None:
                known = False
            for child in package.files or ():
                if ".." in child.parts or child.suffix == ".pyc":
                    continue
                path = package.locate_file(child).resolve()
                if not path.is_relative_to(base):
                    known = False
                    continue
                try:
                    hashes.append([child.as_posix(), sha256(path.read_bytes())])
                except OSError:
                    known = False
            files.append([locked_name, package.version, sorted(hashes)])
        if locked_name and (digest := _WHEEL_HASH.search(line)):
            dependencies.append({"repository": REPOSITORY, "name": locked_name,
                                 "locked": {"version": version, "digest": digest[1]}, "observed": None})
    return dependencies, sha256(canonical(sorted(files))) if known and files else None


def manifest(root: Path, scenario: str, image: dict[str, str] | None) -> dict[str, Any]:
    pins = federated.identities(scenario)
    observed = observe(
        root, REPOSITORY, command=["python", "-I", "synthetic-federation", scenario], image=image,
        randomness=[{"purpose": f"seed_{index}", "seed": value} for index, value in enumerate(federated.SEEDS)],
        inputs=[{"id": f"synthetic:{scenario}:{split}", "digest": pins[split],
                 "split": {"name": "test" if split == "holdout" else split, "digest": pins[split]}}
                for split in ("train", "holdout")],
    )
    dependencies, installed = _receipts(root / "requirements.txt")
    return {**observed, "dependencies": dependencies, "schema_version": "1.1.0", "experiment": {
        **pins, "name": scenario, "seeds": list(federated.SEEDS), "installed_dependencies": installed,
    }}


def prepare(root: Path, scenario: str, image: dict[str, str] | None = None) -> dict[str, Any]:
    """Create a request without expected scores, prior output or build artifacts."""
    if scenario not in federated.SCENARIOS:
        raise ContractError("unknown_synthetic_workload")
    observed = manifest(root, scenario, image)
    check(observed)
    rules = protocol(observed, _now())
    rules["outputs"] = [{"name": OUTPUT, "expected": None, "rule": "exact_bytes", "tolerance": None}]
    for item in rules["preservation"]:
        if item["role"] == "inputs":
            item["digest"] = payload_digest(observed["experiment"])
    return {"scenario": scenario, "manifest": observed, "protocol": rules}


def _check_packet(packet: Any) -> None:
    if (not isinstance(packet, dict) or set(packet) != {"scenario", "manifest", "protocol"}
            or not isinstance(packet["scenario"], str) or packet["scenario"] not in federated.SCENARIOS):
        raise ContractError("invalid_federation_packet")
    observed, rules = packet["manifest"], packet["protocol"]
    check(observed)
    check_protocol(rules)
    if (not observed.get("experiment") or observed["experiment"]["name"] != packet["scenario"]
            or rules["manifest"] != payload_digest(observed)
            or rules["question"] != "byte_reproduction"
            or rules["outputs"] != [{"name": OUTPUT, "expected": None, "rule": "exact_bytes", "tolerance": None}]):
        raise ContractError("federation_packet_mismatch")


def record_attempt(
    root: Path, packet: dict[str, Any], slot: str, operator: str, attempt: int,
) -> tuple[dict[str, Any], bytes | None]:
    """Execute only the selected built-in synthetic workload, in a fresh process."""
    _check_packet(packet)
    observed, rules = packet["manifest"], packet["protocol"]
    scheduled = next((row for row in rules["plan"] if row["slot"] == slot), None)
    if scheduled is None or not 1 <= attempt <= scheduled["maximum_attempts"]:
        raise ContractError("unplanned_attempt")
    if manifest(root, packet["scenario"], observed["image"]) != observed:
        raise ContractError("experiment_environment_changed")
    registered = parse_time(rules["registered_at"])
    if _now() < registered:
        raise ContractError("protocol_not_yet_registered")
    while _now() == registered:
        time.sleep(0.05)
    if _now() >= parse_time(rules["expires_at"]):
        raise ContractError("protocol_expired")
    started = _text(_now())
    run = {"schema_version": "1.1.0", "synthetic": True, "protocol": payload_digest(rules),
           "manifest": payload_digest(observed), "slot": slot, "attempt": attempt, "operator": operator,
           "started_at": started, "finished_at": started, "clean_start": True, "received": [], "status": "failed",
           "failure": "output_not_understood", "outputs": [],
           "resources": None}
    _check_run(run, {item["slot"]: item for item in rules["plan"]})
    before = time.monotonic()
    usage_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    data = None
    with tempfile.TemporaryDirectory() as isolated:
        try:
            child = subprocess.run([sys.executable, "-I", "-c", _WORKER, str(root.resolve() / "src"), packet["scenario"]],
                                   cwd=isolated, env={}, capture_output=True, timeout=60, check=False)
            if child.returncode:
                run["failure"] = "exit_code_not_zero"
            else:
                value = loads(child.stdout)
                pins = {key: observed["experiment"][key] for key in ("code", "configuration", "model", "train", "holdout")}
                if (isinstance(value, dict) and value.get("scenario") == packet["scenario"] and value.get("synthetic") is True
                        and value.get("identities") == pins and canonical(value) == child.stdout):
                    data = child.stdout
                    run.update(status="completed", failure=None,
                               outputs=[{"name": OUTPUT, "digest": sha256(data), "values": None}])
        except subprocess.TimeoutExpired:
            run["failure"] = "timeout"
        except OSError:
            run["failure"] = "worker_unavailable"
        except ContractError:
            pass
    usage_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    run["resources"] = {
        "wall_ms": int((time.monotonic() - before) * 1000),
        "cpu_ms": int(1000 * (usage_after.ru_utime + usage_after.ru_stime - usage_before.ru_utime - usage_before.ru_stime)),
        "peak_memory_bytes": usage_after.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
    }
    run["finished_at"] = _text(_now())
    return run, data


def compare_attempts(packet: dict[str, Any], attempts: Sequence[tuple[dict[str, Any], bytes | None]], *, at: str) -> dict[str, Any]:
    """Check every run's own copy, then apply the registered byte comparison without inferring approval."""
    _check_packet(packet)
    runs = [run for run, _ in attempts]
    artifacts = {(payload_digest(run), OUTPUT): data for run, data in attempts if data is not None}
    result = compare(packet["protocol"], [packet["manifest"]], runs, at=at, artifacts=artifacts)
    complete = [run for run in runs if run["status"] == "completed"]
    digests = {output["digest"] for run in complete for output in run["outputs"]}
    completed_slots = {run["slot"] for run in complete}
    manifest_digest, protocol_digest = payload_digest(packet["manifest"]), payload_digest(packet["protocol"])
    exact = (len(complete) == len(completed_slots) >= 2 and len(digests) == 1 and all(
        (data := artifacts.get((payload_digest(run), OUTPUT))) is not None
        and run["clean_start"] and run["manifest"] == manifest_digest and run["protocol"] == protocol_digest
        and run["outputs"] == [{"name": OUTPUT, "digest": sha256(data), "values": None}] for run in complete
    ))
    return {"synthetic": True, "independent_acceptance": "NOT_OBTAINED", "same_verified_bytes": exact, "delta": result}


def _read(path: Path) -> bytes:
    with path.open("rb") as handle:
        found = handle.read(_MAX_BYTES + 1)
    if len(found) > _MAX_BYTES:
        raise ContractError("too_large")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    planned = sub.add_parser("prepare")
    planned.add_argument("scenario", choices=tuple(federated.SCENARIOS))
    planned.add_argument("--image", help="owner-reported NAME@sha256:DIGEST")
    record = sub.add_parser("record")
    record.add_argument("packet", type=Path)
    record.add_argument("directory", type=Path)
    record.add_argument("--slot", required=True)
    record.add_argument("--operator", required=True)
    record.add_argument("--attempt", type=int, default=1)
    check_saved = sub.add_parser("compare")
    check_saved.add_argument("packet", type=Path)
    check_saved.add_argument("directories", type=Path, nargs="+")
    args = parser.parse_args()
    if args.action == "prepare":
        image = None
        if args.image:
            version, _, digest = args.image.partition("@")
            image = {"version": version, "digest": digest}
        print(canonical(prepare(ROOT, args.scenario, image)).decode())
        return
    packet = loads(_read(args.packet))
    if args.action == "record":
        _check_packet(packet)
        args.directory.mkdir()
        run, artifact = record_attempt(ROOT, packet, args.slot, args.operator, args.attempt)
        if artifact is not None:
            (args.directory / _ARTIFACT).write_bytes(artifact)
        (args.directory / "run.json").write_bytes(canonical(run) + b"\n")
        return
    attempts = []
    for directory in args.directories:
        run = loads(_read(directory / "run.json"))
        path = directory / _ARTIFACT
        attempts.append((run, _read(path) if path.is_file() else None))
    print(canonical(compare_attempts(packet, attempts, at=_text(_now()))).decode())


if __name__ == "__main__":
    main()
