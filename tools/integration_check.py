#!/usr/bin/env python3
"""Rehearse merging candidate commits in order, and name the first combination that breaks.

  python3 tools/integration_check.py --base C --candidate C [--candidate C ...]
      a plan from Git objects only: ancestry, trees and conflicts. Runs nothing from any commit.
  ... --trusted        also run the generators of every combination. Only for commits you trust.
  ... --tests all      also run the tests on the last combination (or a comma-separated list)

Exit 0: every combination is clean. 1: at least one is not. 2: refused, nothing was decided.
See docs/contracts/integration.md. Never pushes, never writes to the repository it reads.
"""

import argparse
import contextlib
import fcntl
import hashlib
import importlib
import io
import json
import os
import re
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
PREFIX = "fzkml-integration-"
WALK, WALK_OUTPUT = "docs/programme/walk.py", "docs/programme/walk.json"
# Generation may not depend on these. A generator that opens one is never answered from the cache.
UNRELATED = re.compile(r"tests/fixtures/|tests/test_[^/]*\.py\Z|docs/programme/walk\.json\Z|.*\.md\Z")
MAX_CANDIDATES = 64
MAX_PROBLEMS = 500
TIMEOUT = 900
# Runs a command and ends its whole process group when this tool is gone, however it went.
LEASH = """
import os, signal, subprocess, sys, threading
def watch():
    os.read(0, 1)
    os.killpg(0, signal.SIGKILL)
threading.Thread(target=watch, daemon=True).start()
code = subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL)
sys.stdout.flush()
os._exit(code if 0 <= code < 256 else 1)
"""
Problem = dict[str, Any]


class Refused(Exception):
    """The question cannot be answered. The text is a stable code."""


# Git, read-only towards the source


def _environment(home: Path) -> dict[str, str]:
    """No tokens, no user configuration, no hooks and a fixed identity, so commits are repeatable."""
    fixed = {
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
        "HOME": str(home), "TMPDIR": str(home), "LANG": "C.UTF-8", "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUSERBASE": site.getuserbase(),
    }
    for who in ("AUTHOR", "COMMITTER"):
        fixed |= {
            f"GIT_{who}_NAME": "integration-check", f"GIT_{who}_EMAIL": "integration@example.invalid",
            f"GIT_{who}_DATE": "2030-01-01T00:00:00Z",
        }
    return {"PATH": os.environ.get("PATH", os.defpath), **fixed}


class Repository:
    def __init__(self, folder: Path, home: Path) -> None:
        self.folder, self.environment = folder, _environment(home)

    def run(self, *arguments: str, allowed: Sequence[int] = (0,)) -> subprocess.CompletedProcess[bytes]:
        done = subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", *arguments], cwd=self.folder,
            env=self.environment, capture_output=True, check=False, stdin=subprocess.DEVNULL,
        )
        if done.returncode not in allowed:
            raise Refused("git_failed")
        return done

    def text(self, *arguments: str) -> str:
        return self.run(*arguments).stdout.decode("utf-8", "surrogateescape").strip()

    def contains(self, outer: str, inner: str) -> bool:
        return self.run("merge-base", "--is-ancestor", inner, outer, allowed=(0, 1)).returncode == 0

    def files(self, tree: str) -> dict[str, str]:
        """Path to mode and object id."""
        rows = self.run("ls-tree", "-r", "-z", tree).stdout.decode("utf-8", "surrogateescape")
        return {row.split("\t", 1)[1]: row.split("\t", 1)[0] for row in rows.split("\0") if row}


def _accept(source: Repository, commits: Sequence[str]) -> None:
    """Exact commits with their whole history, or nothing."""
    if not all(re.fullmatch(r"[0-9a-f]{40}", commit) for commit in commits):
        raise Refused("moving_reference")  # A branch, a tag or a short id can mean something else later.
    if source.text("rev-parse", "--is-shallow-repository") != "false":
        raise Refused("history_incomplete")
    partial = source.run(
        "config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$", allowed=(0, 1)
    ).stdout
    if partial or (source.folder / source.text("rev-parse", "--git-path", "info/grafts")).exists():
        raise Refused("history_incomplete")
    for commit in commits:
        kind = source.run("cat-file", "-t", commit, allowed=(0, 128))
        if kind.returncode:
            raise Refused("commit_missing")
        if kind.stdout.strip() != b"commit":
            raise Refused("not_a_commit")
    if source.run("rev-list", "--objects", "--quiet", *commits, "--", allowed=(0, 128)).returncode:
        raise Refused("history_incomplete")


# A disposable place


class Workspace:
    """A temporary directory that is removed on every exit, and by the next run after a kill."""

    def __init__(self) -> None:
        _sweep()
        self.path = Path(tempfile.mkdtemp(prefix=PREFIX))
        self._lock = open(self.path / ".lock", "w")  # noqa: SIM115 - held until close
        fcntl.flock(self._lock, fcntl.LOCK_EX)
        self._groups: set[int] = set()
        self._closed = False
        self._guard = threading.Lock()

    def spawn(self, command: Sequence[str], cwd: Path, seconds: int | None = None) -> tuple[int | None, bytes]:
        """Run in its own process group. None as exit code means that it took too long."""
        with tempfile.TemporaryFile(dir=self.path) as output:
            with self._guard:
                if self._closed:
                    raise Refused("interrupted")
                child = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-c", LEASH, *command], cwd=cwd,
                    env=_environment(self.path), stdin=subprocess.PIPE,
                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
                )
                self._groups.add(child.pid)
            try:
                code: int | None = child.wait(seconds or TIMEOUT)
            except subprocess.TimeoutExpired:
                code = None
            finally:
                self._kill(child.pid)
                child.wait()
                assert child.stdin
                child.stdin.close()
                self._groups.discard(child.pid)
            output.seek(0)
            return code, output.read()

    @staticmethod
    def _kill(group: int) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(group, signal.SIGKILL)

    def stop(self) -> None:
        with self._guard:
            self._closed = True
            for group in list(self._groups):
                self._kill(group)

    def close(self) -> None:
        self.stop()
        shutil.rmtree(self.path, ignore_errors=True)
        self._lock.close()


def _sweep() -> None:
    """Remove what a killed run left. A live run holds its lock, so it is never touched."""
    for path in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        with contextlib.suppress(OSError):
            about = path.lstat()
            if path.is_symlink() or about.st_uid != os.getuid():
                continue
            with open(path / ".lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(path, ignore_errors=True)


@contextlib.contextmanager
def _workspace() -> Iterator[Workspace]:
    def interrupt(number: int, _: Any) -> None:
        raise KeyboardInterrupt(number)

    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = {}
    place = None
    try:
        # Outside the main thread Python allows no handlers. The next run then cleans up instead.
        if threading.current_thread() is threading.main_thread():
            before = {number: signal.signal(number, interrupt) for number in signals}
        place = Workspace()
        yield place
    finally:
        for number in before:
            signal.signal(number, signal.SIG_IGN)  # A second signal must not stop the cleanup.
        if place:
            place.close()
        for number, handler in before.items():
            signal.signal(number, handler)


# Merging, from objects only


@dataclass
class Step:
    """The base, or the base with the candidates up to this position."""

    position: int
    candidate: str | None
    state: str = "merged"
    commit: str | None = None
    tree: str | None = None
    covered_by: str | None = None
    merge_bases: list[str] = field(default_factory=list)
    new_commits: int = 0
    problems: list[Problem] = field(default_factory=list)
    checked: bool = False


def _problem(kind: str, path: str | None = None, **more: Any) -> Problem:
    return {"kind": kind, "generator": None, "path": path, "expected": None, "actual": None,
            "detail": None, **more}


class Rehearsal:
    def __init__(self, source: Repository, place: Workspace) -> None:
        self.place = place
        folder = place.path / "rehearsal"
        folder.mkdir()
        self.git = Repository(folder, place.path)
        self.git.run("init", "-q", "--template=")
        # Borrow the objects. New ones are written here, so the source gains nothing.
        objects = (source.folder / source.text("rev-parse", "--git-path", "objects")).resolve()
        (folder / ".git/objects/info").mkdir(exist_ok=True)
        (folder / ".git/objects/info/alternates").write_text(f"{objects}\n")
        self._folders: dict[str, Path] = {}
        self._guard = threading.Lock()

    def tree(self, commit: str) -> str:
        return self.git.text("rev-parse", f"{commit}^{{tree}}")

    def merge(self, onto: str, candidate: str) -> tuple[str | None, list[str]]:
        """The merge commit, or the paths in conflict."""
        done = self.git.run(
            "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", onto, candidate, allowed=(0, 1)
        )
        tree, *paths = done.stdout.decode("utf-8", "surrogateescape").rstrip("\0").split("\0")
        if done.returncode:
            return None, sorted(set(paths))
        return self.git.text("commit-tree", tree, "-p", onto, "-p", candidate, "-m", "rehearsal"), []

    def steps(self, base: str, candidates: Sequence[str]) -> list[Step]:
        steps = [Step(0, None, commit=base, tree=self.tree(base))]
        current, reachable, broken = base, {base: "in_base"}, False
        for position, candidate in enumerate(candidates, 1):
            step = Step(position, candidate)
            steps.append(step)
            if broken:
                step.state = "not_reached"
                continue
            step.merge_bases = sorted(self.git.text("merge-base", "--all", current, candidate).split()) \
                if self._related(current, candidate) else []
            if not step.merge_bases:
                raise Refused("unrelated_history")
            step.new_commits = int(self.git.text("rev-list", "--count", candidate, f"^{current}"))
            if step.new_commits == 0:
                step.covered_by = next(one for one in reachable if self.git.contains(one, candidate))
                step.state = "in_base" if step.covered_by == base else "already_merged"
                step.commit, step.tree = current, self.tree(current)
                continue
            merged, paths = self.merge(current, candidate)
            if merged is None:
                step.state, broken = "conflict", True
                step.problems = [
                    _problem("merge_conflict", path,
                             detail="fixture_collision" if path.startswith("tests/fixtures/") else None)
                    for path in paths
                ]
                continue
            current = merged
            reachable[candidate] = "merged"
            step.commit, step.tree = merged, self.tree(merged)
        return steps

    def _related(self, one: str, other: str) -> bool:
        return self.git.run("merge-base", one, other, allowed=(0, 1)).returncode == 0

    def checkout(self, commit: str) -> Path:
        """One worktree for each tree, in the workspace."""
        tree = self.tree(commit)
        with self._guard:
            if tree not in self._folders:
                folder = self.place.path / f"tree-{len(self._folders)}"
                self.git.run("worktree", "add", "-q", "--detach", str(folder), commit)
                self._folders[tree] = folder
            return self._folders[tree]

    def published_schemas(self, base: str, commit: str) -> list[Problem]:
        """A published schema file never changes (docs/contracts/envelope.md)."""
        before, after = self.git.files(base), self.git.files(commit)
        return [
            _problem("schema_changed" if path in after else "schema_removed", path)
            for path, about in sorted(before.items())
            if path.startswith("schemas/") and path.endswith(".json") and after.get(path) != about
        ]


# Running trusted code


class Cache:
    """Generated digests by the content they were made from.

    The key covers every tracked file except UNRELATED, the interpreter, its packages and this tool.
    A generator that opened an unrelated file or started a process is not stored.
    """

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        self.memory: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        packages = sorted(f"{item.name}=={item.version}" for item in metadata.distributions())
        self._fixed = [sys.version, sys.platform, *packages, hashlib.sha256(HERE.read_bytes()).hexdigest()]

    def key(self, files: dict[str, str]) -> str:
        used = [f"{about}\t{path}" for path, about in sorted(files.items()) if not UNRELATED.match(path)]
        return hashlib.sha256(json.dumps([self._fixed, used]).encode()).hexdigest()

    def lock(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def get(self, key: str) -> dict[str, Any]:
        if key not in self.memory and self.folder:
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                saved = json.loads((self.folder / f"{key}.json").read_bytes())
                if saved["key"] == key and saved["digest"] == _digest(saved["body"]):
                    self.memory[key] = saved["body"]
        return dict(self.memory.get(key, {}))

    def put(self, key: str, found: dict[str, Any]) -> None:
        body = {**self.get(key), **{name: item for name, item in found.items() if item["reusable"]}}
        self.memory[key] = body
        if self.folder:
            self.folder.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=self.folder, suffix=".tmp", delete=False) as file:
                json.dump({"key": key, "digest": _digest(body), "body": body}, file)
            os.replace(file.name, self.folder / f"{key}.json")


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _digest(body: Any) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class Checks:
    def __init__(self, rehearsal: Rehearsal, base: str, cache: Cache, jobs: int,
                 test_timeout: int | None = None) -> None:
        self.rehearsal, self.base, self.cache, self.jobs = rehearsal, base, cache, jobs
        self.test_timeout = test_timeout
        self._slots = threading.Semaphore(jobs)
        self.processes = self.reused = 0

    def _spawn(self, command: Sequence[str], folder: Path,
               seconds: int | None = None) -> tuple[int | None, bytes]:
        with self._slots:
            self.processes += 1
            return self.rehearsal.place.spawn([sys.executable, *command], folder, seconds)

    def _probe(self, folder: Path, names: Sequence[str]) -> dict[str, Any]:
        """Run some generators in one process, with this tool's own guard against network use."""
        descriptor, target = tempfile.mkstemp(dir=self.rehearsal.place.path)
        os.close(descriptor)
        code, _ = self._spawn([str(HERE), "--probe", str(folder), target, *names], folder)
        with contextlib.suppress(ValueError):
            found = json.loads(Path(target).read_bytes())
            if code == 0 and found.keys() == set(names):
                return dict(found)
        reason = "timeout" if code is None else "process_ended"
        return {name: {"files": {}, "error": reason, "reusable": False} for name in names}

    def generate(self, commit: str, only: set[str] | None = None, fresh: bool = False) -> tuple[dict[str, Any], bool]:
        """What the generators of this tree produce, and whether any answer was reused."""
        folder = self.rehearsal.checkout(commit)
        files = self.rehearsal.git.files(commit)
        names = {
            match.group(1) for path in files
            if (match := re.fullmatch(r"tests/gen/([a-z0-9_]+)\.py", path)) and match.group(1) != "__init__"
        } | ({WALK} if WALK in files else set())
        names = names if only is None else names & only
        key = self.cache.key(files)
        with self.cache.lock(key):
            known = {} if fresh else {k: v for k, v in self.cache.get(key).items() if k in names}
            left = sorted(names - known.keys() - {WALK})
            groups = [part for start in range(self.jobs) if (part := left[start :: self.jobs])]
            if WALK in names - known.keys():
                groups.append([WALK])
            with ThreadPoolExecutor(max(len(groups), 1)) as pool:
                found = {k: v for part in pool.map(lambda some: self._probe(folder, some), groups)
                         for k, v in part.items()}
            self.cache.put(key, found)
        self.reused += len(known)
        return {**known, **found}, bool(known)

    def generated(self, commit: str, only: set[str] | None = None, fresh: bool = False) -> list[Problem]:
        """Compare what the generators make with what the tree contains."""
        folder = self.rehearsal.checkout(commit)
        made, reused = self.generate(commit, only, fresh)
        if reused:
            # Never report a failure from memory: what looks wrong is generated again.
            doubtful = {name for name in made if self._compare(folder, name, made[name])[0]}
            made |= self.generate(commit, doubtful, True)[0] if doubtful else {}
        problems, stale = [], []
        for name, result in sorted(made.items()):
            wrong, old = self._compare(folder, name, result)
            problems += wrong
            stale += old
        if only is None:
            # A fixture directory that no generator claims.
            for path in sorted((folder / "tests/fixtures").glob("*/**/*")):
                relative = path.relative_to(folder).as_posix()
                if path.is_file() and relative.split("/")[2] not in made:
                    problems.append(_problem("fixture_stale", relative, actual=_sha256(path.read_bytes())))
        return problems + self._unreadable(folder, stale)

    @staticmethod
    def _compare(folder: Path, name: str, result: dict[str, Any]) -> tuple[list[Problem], list[str]]:
        """Problems of one generator, and which committed records differ from what it makes."""
        if result["error"]:
            return [_problem("generator_failed", generator=name, detail=result["error"])], []
        problems, stale = [], []
        on_disk = {WALK_OUTPUT} if name == WALK else {
            path.relative_to(folder).as_posix()
            for path in (folder / "tests/fixtures" / name).rglob("*") if path.is_file()
        }
        for path in sorted(result["files"].keys() | on_disk):
            expected = result["files"].get(path, {}).get("digest")
            target = folder / path
            actual = _sha256(target.read_bytes()) if target.is_file() else None
            refused = result["files"].get(path, {}).get("problem")
            if refused:
                problems.append(_problem("fixture_verdict", path, generator=name, detail=refused))
            if expected != actual:
                problems.append(_problem(
                    "output_stale" if name == WALK else "fixture_stale", path, generator=name,
                    expected=expected, actual=actual,
                ))
                stale += [path] if actual and name != WALK else []
        return problems, stale

    def _unreadable(self, folder: Path, stale: list[str]) -> list[Problem]:
        """Committed records that the combined schemas no longer accept as their name says."""
        if not stale:
            return []
        descriptor, target = tempfile.mkstemp(dir=self.rehearsal.place.path)
        os.close(descriptor)
        code, _ = self._spawn([str(HERE), "--probe-files", str(folder), target, *stale], folder)
        try:
            found = json.loads(Path(target).read_bytes()) if code == 0 else {}
        except ValueError:
            found = {}
        return [_problem("schema_incompatible", path, detail=found.get(path, "not_checked")) for path in stale
                if found.get(path, "not_checked")]

    def schemas(self, commit: str) -> list[Problem]:
        folder = self.rehearsal.checkout(commit)
        code, output = self._spawn(["tools/check.py", "--schemas"], folder)
        found = self.rehearsal.published_schemas(self.base, commit)
        if code != 0 or not re.search(rb"^schemas: \d+ checked, 0 problems$", output, re.M):
            names = sorted(set(re.findall(rb"^([a-z0-9_]+/[a-z0-9_.-]+\.json)[/:]", output, re.M)))
            found += [_problem("schema_invalid", f"schemas/{name.decode()}") for name in names] or [
                _problem("schema_invalid", detail="timeout" if code is None else "check_failed")
            ]
        return found

    def official(self, commit: str) -> list[Problem]:
        """The repository's own check, run as it is. Nothing above can stand in for it."""
        code, output = self._spawn(["tools/fixtures.py"], self.rehearsal.checkout(commit))
        # Code that ends the process early can exit with 0. Only the last line shows that it finished.
        return [] if code == 0 and re.search(rb"^fixtures: \d+ checked, 0 problems$", output, re.M) else [_problem("fixture_check_failed", "tools/fixtures.py")]

    def tests(self, commit: str, names: Sequence[str]) -> list[str]:
        """Failing test classes. ``names`` empty means all of them."""
        code, output = self._spawn(
            ["tools/run_tests.py", *names], self.rehearsal.checkout(commit), self.test_timeout,
        )
        text = output.decode("utf-8", "replace")
        if code == 0 and re.search(r"^tests: [1-9]\d* run, ", text, re.M):
            return []
        if code is None:
            return ["timeout"]
        if "tests that never run:" in text.splitlines():
            return ["overwritten_test"]
        if names:
            found = re.findall(r"^(?:ERROR|FAIL): \S+ \((?:unittest\.loader\._FailedTest\.)?([\w.]+?)(?:\.\w+)?\)", text, re.M)
        else:
            found = re.findall(r"^--- ([\w.]+)$", text, re.M)
        return sorted(set(found)) or ["unknown"]

    def check(self, step: Step, last: bool) -> None:
        """Fill in one combination. The last one is always run for real, by the tree's own check."""
        assert step.commit
        commit = step.commit
        with ThreadPoolExecutor(2) as pool:
            schemas = pool.submit(self.schemas, commit)
            if last:
                walk = pool.submit(self.generated, commit, {WALK}, True)
                failed = self.official(commit)
                # Only a failure needs the details, generator by generator.
                details = self.generated(commit, fresh=True) if failed else walk.result()
                step.problems = details + ([] if any(item["kind"] != "output_stale" for item in details) else failed)
            else:
                step.problems = self.generated(commit)
            step.problems += schemas.result()
        step.checked = True


def _same(item: Problem) -> tuple[Any, ...]:
    """What makes two problems one. A digest that drifts further is still the same stale file."""
    return item["kind"], item["path"], item["generator"], item["detail"]


def _new(steps: list[Step], *, first_test_failure_only: bool = False) -> list[tuple[Step, list[Problem]]]:
    """What each step breaks that the one before it did not. The base comes first."""
    found, before, earlier_tests = [], set(), set()
    for step in steps:
        fresh = [item for item in step.problems if _same(item) not in before | earlier_tests]
        if fresh:
            found.append((step, fresh))
        before = {_same(item) for item in step.problems}
        if first_test_failure_only:
            earlier_tests.update(_same(item) for item in step.problems if item["kind"] == "test_failed")
    return found


def _combination(rehearsal: Rehearsal, checks: Checks | None, base: str, steps: list[Step], bad: Step,
                 problems: list[Problem]) -> list[str]:
    """Drop earlier candidates one at a time while the same thing still breaks. What is left is needed."""
    if not bad.candidate:
        return []
    earlier = [step.candidate for step in steps[1 : bad.position] if step.state == "merged" and step.candidate]
    wanted = {(item["kind"], item["path"], item["generator"]) for item in problems}
    generators = {item["generator"] for item in problems if item["generator"]}

    def breaks(some: Sequence[str]) -> bool:
        current = base
        for candidate in some:
            merged, _ = rehearsal.merge(current, candidate)
            if merged is None:
                return False  # Another problem, not this one.
            current = merged
        merged, paths = rehearsal.merge(current, str(bad.candidate))
        if merged is None:
            return any(("merge_conflict", path, None) in wanted for path in paths)
        if bad.state == "conflict" or checks is None:
            return False
        found = checks.generated(merged, generators) if generators else []
        if any(kind.startswith("schema") for kind, _, _ in wanted):
            found = found + checks.schemas(merged)
        return any((item["kind"], item["path"], item["generator"]) in wanted for item in found)

    for candidate in list(earlier):
        fewer = [item for item in earlier if item != candidate]
        if breaks(fewer):
            earlier = fewer
    return [*earlier, bad.candidate]


def _failing_tests(checks: Checks, steps: list[Step], names: Sequence[str],
                   every_prefix: bool = False) -> None:
    usable = [step for step in steps if step.commit and step.state == "merged"]
    if every_prefix:
        for step in usable:
            step.problems += [_problem("test_failed", detail=name)
                              for name in checks.tests(str(step.commit), names)]
        return
    # Find where each class that fails on the last combination first failed.
    last = usable[-1]
    failures = set(checks.tests(str(last.commit), names))
    left = failures.copy()
    for step in usable[:-1]:
        if not left:
            break
        folder = checks.rehearsal.checkout(str(step.commit))
        # A class that does not exist yet cannot have failed.
        present = [name for name in sorted(left) if (folder / "tests" / f"{name.split('.')[0]}.py").exists()
                   and (len(parts := name.split(".")) < 2 or re.search(
                       rf"^class {parts[1]}\b", (folder / "tests" / f"{parts[0]}.py").read_text(), re.M))]
        # Runner-level failures need the original invocation. They cannot be selected as test classes.
        if left & {"overwritten_test", "timeout", "unknown"}:
            failing = set(checks.tests(str(step.commit), names)) & left
        else:
            failing = set(checks.tests(str(step.commit), present)) & left if present else set()
        step.problems += [_problem("test_failed", detail=name) for name in sorted(failing)]
        left -= failing
    last.problems += [_problem("test_failed", detail=name) for name in sorted(failures)]


# The report


def _describe(step: Step) -> dict[str, Any]:
    state = "incompatible" if step.problems else "clean" if step.checked else "not_checked"
    return {
        "position": step.position, "tree": step.tree, "state": state,
        "problems": step.problems[:MAX_PROBLEMS], "problems_total": len(step.problems),
    }


def report(base: str, steps: list[Step], introduced: list[dict[str, Any]], *, trusted: bool,
           tests: Sequence[str] | None, every_prefix: bool = False,
           test_timeout: int | None = None) -> dict[str, Any]:
    """The payload. It depends on the commits and the environment, not on time, place or cache."""
    unchecked = [step for step in steps if not step.checked and step.state != "conflict"]
    not_run = []
    if not trusted:
        not_run.append("Any code of any commit: this is a plan from Git objects")
    elif unchecked:
        not_run.append("Combinations after a merge conflict")
    if tests is None:
        not_run.append("Tests")
    elif tests:
        not_run.append("Tests other than the named ones")
    return {
        "schema_version": "1.0.0",
        "mode": "rehearsal" if trusted else "plan",
        "base": {"commit": base, "tree": steps[0].tree},
        "candidates": [{
            "position": step.position, "commit": step.candidate, "state": step.state,
            "covered_by": step.covered_by, "merge_bases": step.merge_bases, "new_commits": step.new_commits,
        } for step in steps[1:]],
        "combinations": [_describe(step) for step in steps],
        "introduced": introduced,
        "last_state": _describe(steps[-1])["state"] if steps[-1].state != "not_reached" else "not_reached",
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform if sys.platform in ("linux", "darwin") else "other",
        },
        "not_run": [*not_run, "Independent review", "Any network, push, workflow or production path"],
        "limitations": [
            "Producer-run on synthetic fixtures. A clean rehearsal is not an approval to merge.",
            *([f"Test timeout per invocation: {test_timeout or TIMEOUT} seconds."] if tests is not None else []),
            *(["Tests ran on every reached prefix, including the base."] if every_prefix else []),
        ],
        "independent_acceptance": "NOT_OBTAINED",
    }


def check(repository: Path, base: str, candidates: Sequence[str], *, trusted: bool = False,
          tests: Sequence[str] | None = None, cache: Path | None = None, jobs: int | None = None,
          every_prefix: bool = False, test_timeout: int | None = None,
          progress: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """Returns the report payload. ``tests=()`` runs all tests, None none. Raises Refused."""
    if not candidates or len(candidates) > MAX_CANDIDATES:
        raise Refused("candidate_count")
    if tests is not None and not trusted:
        raise Refused("tests_need_trust")
    if tests is None and (every_prefix or test_timeout is not None):
        raise Refused("test_options_need_tests")
    if test_timeout is not None and test_timeout < 1:
        raise Refused("invalid_test_timeout")
    if jobs is not None and jobs < 1:
        raise Refused("invalid_jobs")
    jobs = jobs or os.cpu_count() or 1

    def work(place: Workspace) -> dict[str, Any]:
        source = Repository(repository.resolve(), place.path)
        _accept(source, [base, *candidates])
        rehearsal = Rehearsal(source, place)
        steps = rehearsal.steps(base, candidates)
        checks = Checks(rehearsal, base, Cache(cache), jobs, test_timeout) if trusted else None
        usable = [step for step in steps if step.commit and step.state == "merged"]
        if checks:
            pool = ThreadPoolExecutor(jobs)
            try:
                # The last one first: it is the answer that matters most, and it fills the cache.
                waiting = {pool.submit(checks.check, step, step is usable[-1]): step for step in usable[::-1]}
                for done, step in waiting.items():
                    done.result()
                    progress(f"{step.position}/{len(candidates)}: {_describe(step)['state']}")
            finally:
                if sys.exc_info()[0]:
                    place.stop()
                pool.shutdown(cancel_futures=True)
            if tests is not None:
                _failing_tests(checks, steps, tests, every_prefix)
        else:
            for step in usable:
                step.problems = rehearsal.published_schemas(base, str(step.commit))
        for last, step in zip(steps, steps[1:], strict=False):
            if step.covered_by:  # Nothing was added, so the answer is the one before.
                step.problems, step.checked = last.problems, last.checked
        introduced = [{
            "position": step.position, "candidate": step.candidate,
            "kinds": sorted({item["kind"] for item in problems}), "problems": len(problems),
            "combination": _combination(rehearsal, checks, base, steps, step, problems),
        } for step, problems in _new(steps, first_test_failure_only=tests is not None and not every_prefix)]
        if checks:
            progress(f"{checks.processes} processes, {checks.reused} generator results reused")
        return report(base, steps, introduced, trusted=trusted, tests=tests,
                      every_prefix=every_prefix, test_timeout=test_timeout)

    with _workspace() as place, ThreadPoolExecutor(1) as worker:
        result = worker.submit(work, place)
        try:
            # A signal that arrives just before the main thread sleeps is handled only when it wakes up.
            while not wait([result], timeout=0.1).done:
                pass
        except BaseException:
            place.stop()  # Ends every process, so the worker ends too.
            raise
        return result.result()


def seal_report(payload: dict[str, Any], *, at: str | None = None) -> dict[str, Any]:
    """As a record. The commits and the payload digest are repeatable, the time is the clock's."""
    from fzkml_common import seal

    reason = "combination_incompatible" if payload["introduced"] else (
        "plan_only" if payload["mode"] == "plan" else "combinations_clean"
    )
    return seal(
        kind="common.integration", subject_id=f"git:commit:{payload['base']['commit']}", payload=payload,
        purpose="evidence", actor={"id": "tool:integration_check", "role": "producer"}, policy_epoch=0,
        created_at=at if at is not None else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        outcome="NO_DECISION",
        reasons=[reason], invalidated_by=["base_moved", "candidate_changed", "input_changed"],
    )


# Inside a rehearsed tree. Only the standard library is loaded before the tree's own code.


def _enter(root: Path) -> list[bool]:
    """Refuse the network and notice what a cached answer could not account for."""
    touched = [False]
    top = str(root) + os.sep

    def watch(event: str, arguments: tuple[Any, ...]) -> None:
        if event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"):
            raise RuntimeError("network use refused")
        if event in ("subprocess.Popen", "os.posix_spawn", "os.fork", "os.system", "os.exec"):
            touched[0] = True
        elif event in ("open", "os.listdir", "os.scandir") and arguments and isinstance(arguments[0], (str, bytes)):
            name = os.path.abspath(os.fsdecode(arguments[0]))
            relative = name[len(top):] if name.startswith(top) else ""
            if event != "open":
                relative += "/"
            if UNRELATED.match(relative):
                touched[0] = True

    sys.addaudithook(watch)
    # This tool's own folder must not stand in for the rehearsed one.
    sys.path[:] = [entry for entry in sys.path if Path(entry or ".").resolve() != HERE.parent]
    sys.path[:0] = [str(root / part) for part in ("tools", "src", "tests")]
    return touched


def _probe(root: Path, target: Path, names: Sequence[str]) -> None:
    touched = _enter(root)
    results = {}
    if list(names) == [WALK]:
        import runpy

        sys.path.append(str(root))
        output, error = io.StringIO(), None
        try:
            with contextlib.redirect_stdout(output):
                runpy.run_path(str(root / WALK), run_name="__main__")
        except Exception as problem:  # noqa: BLE001 - whatever the tree raises is its result
            error = type(problem).__name__
        data = output.getvalue().encode()
        results[WALK] = {"files": {WALK_OUTPUT: {"digest": _sha256(data),
                                                 "problem": None}}, "error": error}
    else:
        fixtures = importlib.import_module("fixtures")
        for name in names:
            files, error = {}, None
            try:
                made = importlib.import_module(f"gen.{name}").build()
                wrong = {text.split(":", 1)[0] for text in fixtures.problems(
                    {f"{name}/{key}": data for key, data in made.items()})}
                for key, data in made.items():
                    full = f"{name}/{key}"
                    files[f"tests/fixtures/{full}"] = {
                        "digest": _sha256(data),
                        "problem": f"got_{fixtures.verdict(data)}" if full in wrong else None,
                    }
            except Exception as problem:  # noqa: BLE001
                code = getattr(problem, "code", None)
                error = code if isinstance(code, str) else type(problem).__name__
            # Later generators share this process and its modules, so the mark stays.
            results[name] = {"files": files, "error": error, "reusable": not touched[0] and error is None}
    if WALK in results:
        results[WALK]["reusable"] = not touched[0] and results[WALK]["error"] is None
    target.write_text(json.dumps(results))


def _probe_files(root: Path, target: Path, names: Sequence[str]) -> None:
    _enter(root)
    fixtures = importlib.import_module("fixtures")
    found = {}
    for name in names:
        match = fixtures.NAME.match(name.split("/", 3)[3])
        got = fixtures.verdict((root / name).read_bytes())
        found[name] = None if match and got == (match.group(1) or "valid") else f"got_{got}"
    target.write_text(json.dumps(found))


def _print(payload: dict[str, Any]) -> None:
    print(f"base {payload['base']['commit']} tree {payload['base']['tree']}")
    states = {item["position"]: item for item in payload["combinations"]}
    print(f"  0 base                                     {states[0]['state']}")
    for item in payload["candidates"]:
        print(f"{item['position']:3} {item['commit']} {states[item['position']]['state']} ({item['state']})")
    for number, bad in enumerate(payload["introduced"]):
        first = "first incompatible" if number == 0 else "then"
        print(f"{first}: position {bad['position']}, {bad['problems']} new: {', '.join(bad['kinds'])}")
        for commit in bad["combination"]:
            print(f"  needs {commit}")
        inherited = {_same(item) for item in states.get(bad["position"] - 1, {"problems": []})["problems"]}
        for item in (one for one in states[bad["position"]]["problems"] if _same(one) not in inherited):
            print(f"  {item['kind']}: {item['path'] or ''} {item['detail'] or ''}".rstrip())
            if item["generator"]:
                print(f"    generator {item['generator']}")
            if item["expected"] or item["actual"]:
                print(f"    expected  {item['expected']}\n    actual    {item['actual']}")
    print(f"last combination: {payload['last_state']}")


def main(arguments: Sequence[str]) -> int:
    if arguments[:1] in (["--probe"], ["--probe-files"]):
        work = _probe if arguments[0] == "--probe" else _probe_files
        work(Path(arguments[1]), Path(arguments[2]), arguments[3:])
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repository", type=Path, default=HERE.parents[1])
    parser.add_argument("--base", required=True)
    parser.add_argument("--candidate", action="append", required=True)
    parser.add_argument("--trusted", action="store_true", help="you trust the code of every commit named")
    parser.add_argument("--tests", metavar="all|NAME,...")
    parser.add_argument("--tests-every-prefix", action="store_true", help="run the tests at every reached prefix")
    parser.add_argument("--test-timeout", type=int, metavar="SECONDS", help="limit each test runner invocation")
    parser.add_argument("--cache", type=Path, help="keep generated digests here between runs")
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--report", type=Path, help="write the sealed report here")
    parser.add_argument("--at", metavar="UTC", help="pin the report creation time for a repeatable record")
    given = parser.parse_args(arguments)
    tests = None if given.tests is None else [] if given.tests == "all" else given.tests.split(",")
    sys.path.insert(0, str(HERE.parents[1] / "src"))
    if given.at is not None:
        from fzkml_common import ContractError, parse_time

        try:
            parse_time(given.at)
        except ContractError:
            parser.error("--at expects YYYY-MM-DDTHH:MM:SSZ")
    started = time.monotonic()
    try:
        payload = check(
            given.repository, given.base, given.candidate, trusted=given.trusted, tests=tests,
            cache=given.cache, jobs=given.jobs, progress=lambda text: print(text, file=sys.stderr),
            every_prefix=given.tests_every_prefix, test_timeout=given.test_timeout,
        )
    except Refused as error:
        print(f"REFUSED {error}")
        return 2
    except KeyboardInterrupt:
        print("INTERRUPTED, cleaned up")
        return 130
    record = seal_report(payload, at=given.at)
    if given.report:
        given.report.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    _print(payload)
    print(f"report {record['envelope']['subject']['digest']}")
    print(f"{time.monotonic() - started:.1f} s", file=sys.stderr)
    return int(bool(payload["introduced"]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
