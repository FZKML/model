#!/usr/bin/env python3
"""Generate synthetic fixtures, or check that committed ones are reproducible.

Each tests/gen/<module>.py defines build() -> dict[str, bytes], keyed by path under
tests/fixtures/<module>/. See docs/contracts/fixtures.md.
"""

import argparse
import importlib
import re
import sys

import offline

offline.install()

from fzkml_common import ContractError, load

FIXTURES = offline.ROOT / "tests" / "fixtures"
GENERATORS = offline.ROOT / "tests" / "gen"
NAME = re.compile(r"(?:valid/[a-z0-9-]+|invalid/([a-z0-9_]+)--[a-z0-9-]+)\.json\Z")


def expected() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(GENERATORS.glob("*.py")):
        if path.stem == "__init__":
            continue
        for name, data in importlib.import_module(f"gen.{path.stem}").build().items():
            files[f"{path.stem}/{name}"] = data
    return files


def verdict(data: bytes) -> str:
    try:
        load(data)
    except ContractError as error:
        return error.code
    return "valid"


def problems(files: dict[str, bytes]) -> list[str]:
    found = []
    for name, data in files.items():
        match = NAME.match(name.split("/", 1)[1])
        if not match:
            found.append(f"{name}: name does not follow the convention")
            continue
        want, got = match.group(1) or "valid", verdict(data)
        if want != got:
            found.append(f"{name}: expected {want}, got {got}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="rewrite fixtures")
    arguments = parser.parse_args()
    files = expected()
    failures = problems(files)
    if arguments.write and not failures:
        for name, data in files.items():
            target = FIXTURES / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    on_disk = {
        path.relative_to(FIXTURES).as_posix(): path.read_bytes()
        for path in FIXTURES.rglob("*")
        if path.is_file()
    }
    for name in sorted(files.keys() | on_disk.keys()):
        if files.get(name) != on_disk.get(name):
            reason = "not generated" if name not in files else "missing or different on disk"
            failures.append(f"{name}: {reason}")
    for failure in failures:
        print(failure)
    print(f"fixtures: {len(files)} checked, {len(failures)} problems")
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
