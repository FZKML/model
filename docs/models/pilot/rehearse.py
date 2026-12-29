#!/usr/bin/env python3
"""Reproduce the two-route operator rehearsal using only built-in synthetic fixtures."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))

import offline

from dataclasses import replace

from fzkml_common import canonical, load
from model_manifest.pilot import preflight
from model_manifest.runtime_replay import Target, run_recording
from model_support import ModelWorld
from pilot_support import material_for, runtime_recording
from trust_support import T1

BUNDLE = Path(__file__).with_name("bundle.json")
MEASUREMENTS = (
    "citation_validity",
    "correctness",
    "cost_per_verified_result",
    "first_token_latency_ms",
    "output_tokens_per_second",
    "peak_accelerator_memory_bytes",
    "peak_host_memory_bytes",
    "prompt_tokens_per_second",
)


def _route(route, target):
    world = ModelWorld()
    try:
        nomination, evidence, _ = material_for(world, route)
        engine = replace(evidence.engine, backend="vllm")
        identity = replace(evidence.expected, backend="vllm")
        material = replace(evidence, engine=engine, expected=identity)
        epoch = world.engine.store.epoch
        assessment = preflight(nomination, route=route, now=T1, policy_epoch=epoch, material=material)
        runs = {}
        for scenario, warm, cancel, expected in (
            ("cold", False, False, "REHEARSED"),
            ("warm", True, False, "REHEARSED"),
            ("cancellation", True, True, "CANCELLED"),
        ):
            workload, recording = runtime_recording(identity, warm=warm, cancel=cancel)
            report = run_recording(assessment, engine, target, recording, workload, now=T1, policy_epoch=epoch)
            if report["status"] != expected or not report["teardown_verified"]:
                raise SystemExit(f"{route} {scenario} rehearsal failed: {report['reason']}")
            runs[scenario] = report
        return {
            "route": route, "preflight_digest": assessment["envelope"]["digest"],
            "recorded": runs, "live_measurements": dict.fromkeys(MEASUREMENTS),
        }
    finally:
        world.close()


def rehearse(route: str = "both") -> dict:
    bundle = load(BUNDLE.read_bytes())
    plan = bundle["payload"]
    routes = {entry["route"]: entry for entry in plan["routes"]}
    selected = tuple(routes) if route == "both" else (route,)
    if route != "both" and route not in routes:
        raise ValueError("unknown route")
    if plan["status"] != "PREPARATION_BLOCKED" or plan["runtime"]["name"] != "vllm":
        raise SystemExit("rehearsal dossier changed")
    return {
        "schema_version": "1.0.0", "synthetic": True, "authorizes_run": False,
        "live_status": "UNASSESSED", "bundle_digest": bundle["envelope"]["digest"],
        "pending_owner_decisions": plan["owner_decisions"],
        "routes": [
            _route(name, Target(routes[name]["weight_format"], "linux", "cuda"))
            for name in selected
        ],
    }


def main() -> None:
    offline.install()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route", choices=("both", "generalist", "coding"), default="both")
    arguments = parser.parse_args()
    sys.stdout.buffer.write(canonical(rehearse(arguments.route)) + b"\n")


if __name__ == "__main__":
    main()
