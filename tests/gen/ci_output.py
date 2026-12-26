"""Synthetic copies of the files Core and OS CI write (#25). Same shape, invented content."""

import json
import re
from typing import Any

from fzkml_common import Record
from support import NOW, copy, encode, reseal

from .ci_event import COMMIT

import adapters.core.outputs as core_outputs  # isort: skip  # gen.ci_event makes adapters importable.
import adapters.os.outputs as os_outputs  # isort: skip

ONE, TWO, THREE = "1" * 64, "2" * 64, "3" * 64
RUN = {"id": 101, "run_attempt": 1, "event": "push", "head_sha": COMMIT}

JOURNAL = {
    "version": 1, "profile": "contract", "source_sha": COMMIT, "workflow_run": "101", "attempt": "1",
    "status": "completed", "limitations": ["synthetic"],
    "repetitions": [{"index": 0, "status": "completed", "seconds": 1.5}, {"index": 1, "status": "cancelled", "seconds": None}],
}
OUTCOME = {
    "version": 1, "profile": "contract", "source_sha": COMMIT, "workflow_run": "101", "attempt": "1",
    "computation": {"status": "completed", "repetitions": ["completed"]}, "journal": "valid",
    "publication": "withheld:not-approved", "upload": False, "limitations": ["synthetic"],
}
GATES = {
    "schema_version": "1.0.0", "source_commit": COMMIT, "source_dirty": False, "source_ref": "refs/heads/main",
    "provenance": {"python": "3.13.0", "os_arch": "synthetic", "workflow_run": "101", "workflow_attempt": "1",
                   "native_binary_sha256": ONE, "cargo_lock_sha256": TWO},
    "fixture_id": "ci-evidence-fixture-v1", "fixture_sha256": THREE, "source_files": {"src/synthetic.py": ONE},
    "gates": [{"issue": 116, "id": "synthetic-pass", "expected": "completed", "observed": "completed", "raw": {"x": 0.5}},
              {"issue": 117, "id": "synthetic-rejection", "expected": "rejected", "observed": "rejected", "raw": {"x": 1}}],
    "claims": [], "limitations": ["synthetic"],
}
EVIDENCE: dict[str, Any] = {
    "schema_version": "1.1.0", "record_kind": "emulator", "name": "synthetic-suite", "created_utc": NOW,
    "source_revision": COMMIT, "source_tree_clean": True, "payload": "kernel", "outcome": "pass", "expected_outcome": "pass",
    "artifacts": [{"role": "kernel", "path": "target/synthetic", "sha256": ONE, "bytes": 3, "version": None}],
    "firmware": {"name": "ovmf", "version": "1", "pinned": True, "files": [{"role": "code", "path": "/synthetic", "sha256": TWO}]},
    "machine": {}, "command": ["qemu-synthetic", "-serial", "file:/home/synthetic/serial.log"],
    "serial": {"path": "serial.log", "sha256": THREE, "bytes": 9},
    "exit": {"debug_exit_value": 16, "process_exit_code": 33, "timed_out": False, "duration_ms": 1},
    "tests": [{"name": "ktest.synthetic.one", "outcome": "pass"}, {"name": "ktest.synthetic.two", "outcome": "pass"}],
    "panic": {"detected": False, "message": None},
    "environment": {"harness": "synthetic", "harness_version": "1", "host_os": "synthetic", "runner_image": None},
}
DIAGNOSTICS = {
    "lane": "os-kernel", "record_kind": "ci-diagnostics", "trust": "untrusted", "repository": "FZKML/fzkml-os", "sha": COMMIT,
    "ref": "refs/heads/main", "event": "push", "workflow": "ci", "job": "os-kernel", "run_id": "101", "run_attempt": "1",
    "runner_os": "Linux", "runner_arch": "X64", "image_os": "ubuntu24", "image_version": "20300101.1", "started_utc": NOW,
}
MATRIX = {"lane": "test-matrix", "result": "zero-evidence", "records": 7, "kernel_records": 7, "filled_cells": 0, "rows": 14,
          "cells": {"pass": 0, "fail": 0, "pending": 66, "n/a": 4}, "min_records": 0}

SAMPLES: dict[str, dict[str, Any]] = {
    "fzkml/ci-run-1.0.0": JOURNAL, "fzkml/research-outcome-1": OUTCOME, "fzkml/evidence-gates-1.0.0": GATES,
    "fzkml-os/evidence-1": EVIDENCE, "fzkml-os/ci-diagnostics": DIAGNOSTICS, "fzkml-os/test-matrix-result": MATRIX,
}


def read(format: str, body: Any = None, **options: Any) -> Record:
    module = os_outputs if format.startswith("fzkml-os/") else core_outputs
    data = body if isinstance(body, bytes) else json.dumps(SAMPLES[format] if body is None else body).encode()
    return module.read_output(format, data, **{"created_at": NOW, "run": RUN, **options})


def build() -> dict[str, bytes]:
    named = {re.sub(r"[/.]", "-", name): read(name) for name in SAMPLES}
    leaked = copy(named["fzkml-os-evidence-1"])
    leaked["payload"]["command"] = ["synthetic"]
    return {
        **{f"valid/{name}.json": encode(record) for name, record in named.items()},
        "invalid/unknown_field--command-line.json": encode(reseal(leaked)),
    }
