#!/usr/bin/env python3
"""Offline entry point for every check.

  python3 tools/check.py               schemas, fixtures and tests
  python3 tools/check.py --receipt F   also write a producer receipt to F
  python3 tools/check.py --file F      verify one record file
"""

import argparse
import importlib.metadata
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import offline

offline.install()

from jsonschema import Draft202012Validator

from fzkml_common import ContractError, canonical, load, seal, sha256
from fzkml_common.schema import schemas

STEPS = (
    "tools/check.py --schemas",
    "tools/fixtures.py",
    "tools/run_tests.py",
)


def _objects(node: Any, where: str) -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(node, dict):
        kinds = node.get("type")
        # Conditional branches refine an object that is closed elsewhere.
        refines = where.rsplit("/", 1)[-1] in ("if", "then", "else", "properties", "$defs")
        if kinds == "object" or (isinstance(kinds, list) and "object" in kinds) or (
            kinds is None and isinstance(node.get("properties"), dict) and not refines
        ):
            yield where, node
        for key, value in node.items():
            yield from _objects(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _objects(value, f"{where}/{index}")


def check_schemas() -> int:
    """Every schema is valid 2020-12, versioned by path, and closed to unknown fields."""
    failures = []
    # The record wrapper hands these two to the schema their own version selects.
    delegated = {
        "common/record-1.0.0.json/properties/envelope",
        "common/record-1.0.0.json/properties/payload",
    }
    found = schemas()
    for name, schema in found.items():
        if schema.get("$schema") != Draft202012Validator.META_SCHEMA["$id"]:
            failures.append(f"{name}: not declared as JSON Schema 2020-12")
        Draft202012Validator.check_schema(schema)
        version = re.fullmatch(r"[a-z0-9_]+/[a-z0-9_]+-([0-9]+\.[0-9]+\.[0-9]+)\.json", name)
        if not version:
            failures.append(f"{name}: path is not <module>/<name>-<version>.json")
        declared = schema.get("properties", {}).get("schema_version", {}).get("const")
        if version and declared and declared != version.group(1):
            failures.append(f"{name}: schema_version does not match the file name")
        for where, node in _objects(schema, name):
            closed = (
                node.get("additionalProperties") is False
                or node.get("unevaluatedProperties") is False
            )
            if not closed and where not in delegated:
                failures.append(f"{where}: object accepts unknown fields")
    for failure in failures:
        print(failure)
    print(f"schemas: {len(found)} checked, {len(failures)} problems")
    return bool(failures)


def _run(step: str) -> tuple[str, int, bytes]:
    done = subprocess.run(
        [sys.executable, *step.split()],
        cwd=offline.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
    )
    return step, done.returncode, done.stdout


def _git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=offline.ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def write_receipt(target: Path, results: list[tuple[str, int, bytes]]) -> None:
    checks, skipped = [], []
    for step, code, output in results:
        skipped += re.findall(r"^skipped: (.*)$", output.decode("utf-8", "replace"), re.M)
        ran = re.search(rb"tests: (\d+) run, (\d+) skipped", output)
        checks.append({
            "command": f"python3 {step}",
            "expected_exit": 0,
            "observed_exit": code,
            "tests_run": int(ran.group(1)) if ran else 0,
            "tests_skipped": int(ran.group(2)) if ran else 0,
            "output_digest": sha256(output),
        })
    commit = _git("rev-parse", "HEAD")
    payload = {
        "schema_version": "1.0.0",
        "source_commit": commit,
        "source_tree": _git("rev-parse", "HEAD^{tree}"),
        "source_clean": not _git("status", "--porcelain"),
        "environment": {
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "jsonschema": importlib.metadata.version("jsonschema"),
            "platform": sys.platform if sys.platform in ("linux", "darwin", "win32") else "other",
        },
        "checks": checks,
        "not_run": [
            *(f"Skipped test {name.strip()}" for name in skipped),
            "Independent review", "Any network, model, dataset or production path",
        ],
        "limitations": ["Producer-run on synthetic fixtures; not independent verification."],
        "independent_acceptance": "NOT_OBTAINED",
    }
    record = seal(
        kind="common.receipt",
        subject_id=f"git:commit:{commit}",
        payload=payload,
        purpose="evidence",
        actor={"id": "tool:check", "role": "producer"},
        policy_epoch=0,
        created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        outcome="NO_DECISION",
        reasons=["producer_result_only"],
        invalidated_by=["input_changed", "source_commit_changed"],
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(canonical(record) + b"\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--schemas", action="store_true", help="check schemas only")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--receipt", type=Path)
    arguments = parser.parse_args()
    if arguments.schemas:
        return check_schemas()
    if arguments.file:
        try:
            load(arguments.file.read_bytes())
        except ContractError as error:
            print(f"REJECTED {error}")
            return 1
        print("VALID structure and digests; this grants no authority")
        return 0
    with ThreadPoolExecutor(min(len(STEPS), os.cpu_count() or 1)) as pool:
        results = list(pool.map(_run, STEPS))
    for _, _, output in results:
        sys.stdout.write(output.decode("utf-8", "replace"))
    if arguments.receipt:
        write_receipt(arguments.receipt, results)
    failed = [step for step, code, _ in results if code]
    print("FAILED: " + ", ".join(failed) if failed else "all checks passed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
