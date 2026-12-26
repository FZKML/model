"""Rehearse a rerun on this machine: two clean processes, one known calculation.

python -m reproduction.rehearse [--image NAME@sha256:DIGEST]

Runs ``reference.py`` and nothing else. One person on one machine can show repeatability at most. The
second operator and the approved rule stay missing, and the delta says so.
"""

from __future__ import annotations

import argparse
import json
import resource
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, payload_digest, sha256

from . import compare, missing
from .observe import observe
from .reference import SEED

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "reference.py"
REPOSITORY = "github.com/fzkml/model"
FORMATS = ("binary32", "binary64", "fixed16", "fixed65536")
PLAN = (("clean-1", "first"), ("clean-2", "first"), ("rerun", "second"))


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def protocol(manifest: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Fixed before the first run. Nobody has approved it, and no field here can pretend that."""
    until = _text(now + timedelta(days=90))
    kept = {
        "source": payload_digest(manifest["repositories"][0]), "locks": manifest["repositories"][0]["locks"][0]["digest"],
        "toolchain": manifest["repositories"][0]["toolchains"][0]["digest"], "inputs": sha256(SCRIPT.read_bytes()),
    }
    return {
        "schema_version": "1.0.0", "synthetic": True, "question": "byte_reproduction",
        "manifest": payload_digest(manifest), "registered_at": _text(now), "expires_at": until,
        "outputs": [{"name": key, "expected": None, "rule": "exact_bytes", "tolerance": None} for key in FORMATS],
        "approval": None, "allowed_differences": [], "approved_dependencies": [],
        "plan": [{"slot": slot, "operator": operator, "maximum_attempts": 1} for slot, operator in PLAN],
        "withheld": ["build_artifacts", "expected_outputs", "first_run_results"],
        "preservation": [
            {"role": role, "digest": digest, "keep_until": until, "custodian": "repository"}
            for role, digest in kept.items()
        ],
    }


def execute(script: Path, seconds: int = 60) -> tuple[str, str | None, list[dict[str, Any]], dict[str, int]]:
    """Status, failure, outputs and resources of one process with no environment and an empty folder."""
    before, start = resource.getrusage(resource.RUSAGE_CHILDREN), time.monotonic()
    failure, outputs = None, []
    with tempfile.TemporaryDirectory() as empty:
        try:
            done = subprocess.run(
                [sys.executable, "-I", "-S", str(script)], cwd=empty, env={}, capture_output=True, check=False, timeout=seconds
            )
            if done.returncode:
                failure = "exit_code_not_zero"
            else:
                values = json.loads(done.stdout)
                outputs = [{"name": key, "digest": sha256(canonical(values[key])), "values": values[key]} for key in FORMATS]
        except subprocess.TimeoutExpired:
            failure = "timeout"
        except (ValueError, KeyError, TypeError, ContractError):
            failure = "output_not_understood"
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    spent = {
        "wall_ms": int(1000 * (time.monotonic() - start)),
        "cpu_ms": int(1000 * (after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime)),
        # The largest child so far. Linux counts in KiB, macOS in bytes.
        "peak_memory_bytes": after.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
    }
    return ("failed" if failure else "completed"), failure, outputs, spent


def rehearse(root: Path, image: dict[str, str] | None = None, script: Path = SCRIPT) -> dict[str, Any]:
    code = sha256(script.read_bytes())
    manifest = observe(
        root, REPOSITORY, image=image, command=["python", "-I", "-S", script.name],
        randomness=[{"purpose": "synthetic_numbers", "seed": SEED}],
        inputs=[{"id": "synthetic:reference.py", "digest": code, "split": {"name": "whole", "digest": code}}],
    )
    plan = protocol(manifest, _now())
    runs = []
    for slot, operator in PLAN:
        if operator != "first":
            continue  # Nobody can be their own second operator.
        while _text(_now()) <= plan["registered_at"]:
            time.sleep(0.05)
        started = _text(_now())
        status, failure, outputs, spent = execute(script)
        runs.append({
            "schema_version": "1.1.0", "synthetic": True, "protocol": payload_digest(plan),
            "manifest": payload_digest(manifest), "slot": slot, "attempt": 1, "operator": "rehearsal:this-machine",
            "started_at": started, "finished_at": _text(_now()), "clean_start": True, "received": [],
            "status": status, "failure": failure, "outputs": outputs, "resources": spent,
        })
    delta = compare(plan, [manifest], runs, at=_text(_now()))
    return {"manifest": manifest, "protocol": plan, "runs": runs, "delta": delta}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--image", help="as reported by whoever started this container")
    arguments = parser.parse_args()
    image = None
    if arguments.image:
        version, _, digest = arguments.image.partition("@")
        image = {"version": version, "digest": digest}
    found = rehearse(HERE.parents[1], image)
    first, second = ([(o["name"], o["digest"]) for o in run["outputs"]] for run in found["runs"])
    print(json.dumps({
        "manifest": payload_digest(found["manifest"]), "manifest_lacks": missing(found["manifest"]),
        "same_bytes": bool(first) and first == second,
        "outputs": {o["name"]: o["values"] for o in found["runs"][0]["outputs"]},
        "resources": [run["resources"] for run in found["runs"]],
        "findings": {item["question"]: item["status"] for item in found["delta"]["findings"]},
        "problems": sorted({item["code"] for item in found["delta"]["problems"]}),
    }, indent=2))


if __name__ == "__main__":
    main()
