#!/usr/bin/env python3
"""Run the unit tests with network use refused.

With no arguments, every test class runs in its own process, several at a time.
Arguments name modules, classes or tests to run in this process.
"""

import ast
import os
import re
import subprocess
import sys
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import offline

offline.install()


def _classes(suite: unittest.TestSuite) -> Iterator[str]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _classes(item)
        else:
            yield ".".join(item.id().split(".")[:-1])


def _here(names: list[str]) -> bool:
    suite = unittest.TestLoader().loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    print(f"tests: {result.testsRun - len(result.skipped)} run, {len(result.skipped)} skipped")
    for test, _ in result.skipped:
        print(f"skipped: {test.id()}")
    # A run that executed nothing proves nothing, so it fails.
    return result.wasSuccessful() and result.testsRun > len(result.skipped)


def _spawn(name: str) -> tuple[bool, int, int, str]:
    done = subprocess.run(
        [sys.executable, __file__, name], capture_output=True, text=True, check=False
    )
    counts = re.search(r"^tests: (\d+) run, (\d+) skipped$", done.stdout, re.M)
    ran, skipped = (int(counts.group(1)), int(counts.group(2))) if counts else (0, 0)
    return done.returncode == 0 and ran > 0, ran, skipped, done.stdout + done.stderr


def _hidden(folder: Path) -> list[str]:
    """Classes and functions replaced by a later one of the same name. The loader never sees them."""
    found = []
    for path in sorted(folder.rglob("*.py")):
        for scope in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(scope, (ast.Module, ast.ClassDef)):
                continue
            seen: dict[str, int] = {}
            for item in scope.body:
                if not isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                # A property's setter and an overload repeat the name on purpose.
                marks = {getattr(mark, "attr", getattr(mark, "id", "")) for mark in item.decorator_list}
                if item.name in seen and not marks & {"setter", "deleter", "getter"}:
                    where = path.relative_to(folder).as_posix()
                    found.append(f"{where}:{item.lineno}: {item.name} hides the one in line {seen[item.name]}")
                if "overload" not in marks:
                    seen[item.name] = item.lineno
    return found


def _everywhere() -> bool:
    tests = str(offline.ROOT / "tests")
    if hidden := _hidden(Path(tests)):
        print("tests that never run:", *hidden, sep="\n")
        return False
    # A module that fails to import shows up here as a class that then fails.
    found = unittest.TestLoader().discover(tests, top_level_dir=tests)
    names = sorted(set(_classes(found)))
    with ThreadPoolExecutor(os.cpu_count() or 1) as pool:
        results = list(pool.map(_spawn, names))
    for _, _, _, output in results:
        for line in re.findall(r"^skipped: .*$", output, re.M):
            print(line)
    for name, (passed, _, _, output) in zip(names, results, strict=True):
        if not passed:
            print(f"--- {name}\n{output}")
    ran, skipped = sum(item[1] for item in results), sum(item[2] for item in results)
    print(f"tests: {ran} run, {skipped} skipped")
    return ran + skipped == found.countTestCases() and ran > 0 and all(item[0] for item in results)


if __name__ == "__main__":
    sys.exit(not (_here(sys.argv[1:]) if len(sys.argv) > 1 else _everywhere()))
