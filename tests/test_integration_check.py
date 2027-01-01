"""Rehearsing merges in order (#142). Every history here is made up, and small."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from fzkml_common import verify
from support import ContractTest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/integration_check.py"
sys.path.append(str(ROOT / "tools"))

import integration_check as tool  # noqa: E402

# A repository with the same layout and commands as this one, in a few lines.
SMALL = {
    "tools/offline.py": "import sys\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
        "sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]\ndef install(): pass\n",
    "tools/fixtures.py": """
import importlib, re, sys
import offline
offline.install()
GENERATORS, FIXTURES = offline.ROOT / "tests/gen", offline.ROOT / "tests/fixtures"
NAME = re.compile(r"(?:valid/[a-z0-9-]+|invalid/([a-z0-9_]+)--[a-z0-9-]+)\\.json\\Z")
def verdict(data):
    limit = int((offline.ROOT / "schemas/small/limit-1.0.0.json").read_text())
    return "valid" if len(data) <= limit else "too_large"
def problems(files):
    return [f"{n}: wrong" for n, d in files.items() if verdict(d) != (NAME.match(n.split("/", 1)[1]).group(1) or "valid")]
def main():
    made = {}
    for path in sorted(GENERATORS.glob("*.py")):
        if path.stem != "__init__":
            made |= {f"{path.stem}/{k}": v for k, v in importlib.import_module(f"gen.{path.stem}").build().items()}
    disk = {p.relative_to(FIXTURES).as_posix(): p.read_bytes() for p in FIXTURES.rglob("*") if p.is_file()}
    bad = len(problems(made)) + (made != disk)
    print(f"fixtures: {len(made)} checked, {bad} problems")
    return bool(bad)
if __name__ == "__main__":
    sys.exit(main())
""",
    "tools/check.py": "import sys, offline\nbad = [p for p in (offline.ROOT / 'schemas').rglob('*.json')"
        " if not p.read_text().strip().isdigit()]\nfor p in bad: print(f'small/{p.name}: not a number')\nprint(f'schemas: 1 checked, {len(bad)} problems')\nsys.exit(bool(bad))\n",
    "tools/run_tests.py": (ROOT / "tools/run_tests.py").read_text(),
    "schemas/small/limit-1.0.0.json": "40\n",
    "src/part_a.py": "A = 'a1'\n",
    "src/part_b.py": "B = 'b1'\n",
    "tests/gen/__init__.py": "",
    "tests/gen/both.py": "from part_a import A\nfrom part_b import B\ndef build(): return {'valid/both.json': (A + B).encode()}\n",
    "tests/gen/alone.py": "def build(): return {'valid/alone.json': b'alone'}\n",
    "tests/fixtures/both/valid/both.json": "a1b1",
    "tests/fixtures/alone/valid/alone.json": "alone",
    "tests/test_small.py": "import unittest, offline\nfrom part_a import A\nfrom part_b import B\n"
        "class Small(unittest.TestCase):\n    def test_sum(self): self.assertNotEqual(A + B, 'a2b2')\n"
        "class Other(unittest.TestCase):\n    def test_fine(self): self.assertTrue(A)\n",
    "docs/programme/walk.py": "from part_b import B\nprint(B)\n",
    "docs/programme/walk.json": "b1\n",
    "notes.md": "one\n",
}
CHANGE_A = {"src/part_a.py": "A = 'a2'\n", "tests/fixtures/both/valid/both.json": "a2b1"}


class Small(ContractTest):
    """A temporary repository, and a temporary directory of its own to look for leftovers in."""

    def setUp(self) -> None:
        self.place = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repository, self.temporary = self.place / "repository", self.place / "temporary"
        self.repository.mkdir()
        self.temporary.mkdir()
        self.enterContext(mock.patch.object(tempfile, "tempdir", str(self.temporary)))
        self.git("init", "-q", "-b", "main")
        self.base = self.commit(SMALL)

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=synthetic", "-c", "user.email=synthetic@example.invalid", *arguments],
            cwd=self.repository, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def commit(self, files: dict[str, str | None], on: str | None = None) -> str:
        if on:
            self.git("checkout", "-q", "--detach", on)
        for name, text in files.items():
            path = self.repository / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "synthetic")
        return self.git("rev-parse", "HEAD")

    def branch(self, files: dict[str, str | None]) -> str:
        return self.commit(files, self.base)

    def check(self, *candidates: str, **options: Any) -> dict[str, Any]:
        payload = tool.check(self.repository, options.pop("base", self.base), candidates, **options)
        verify(tool.seal_report(payload))
        self.assertEqual(list(self.temporary.iterdir()), [])
        return payload

    def trusted(self, *candidates: str, **options: Any) -> dict[str, Any]:
        return self.check(*candidates, trusted=True, **options)

    def rejected(self, code: str, *candidates: str, **options: Any) -> None:
        with self.assertRaises(tool.Refused) as caught:
            self.check(*candidates, **options)
        self.assertEqual(str(caught.exception), code)
        self.assertEqual(list(self.temporary.iterdir()), [])

    def states(self, payload: dict[str, Any]) -> list[str]:
        return [item["state"] for item in payload["combinations"]]


class Drift(Small):
    def setUp(self) -> None:
        super().setUp()
        self.c = self.branch({"notes.md": "two\n"})

    def test_two_green_branches_that_break_together(self) -> None:
        a = self.branch(CHANGE_A)
        b = self.branch({"src/part_c.py": "C = '!'\n", "tests/gen/more.py":
                         "from part_a import A\nfrom part_c import C\n"
                         "def build(): return {'valid/more.json': (A + C).encode()}\n",
                         "tests/fixtures/more/valid/more.json": "a1!"})
        for alone in (a, b):
            self.assertEqual(self.states(self.trusted(alone)), ["clean", "clean"])
        payload = self.trusted(self.c, a, b)
        self.assertEqual(self.states(payload), ["clean", "clean", "clean", "incompatible"])
        [bad] = payload["introduced"]
        self.assertEqual(
            (bad["position"], bad["candidate"], bad["kinds"], bad["combination"]),
            (3, b, ["fixture_stale"], [a, b]),
        )
        [problem] = payload["combinations"][3]["problems"]
        self.assertEqual((problem["generator"], problem["path"]), ("more", "tests/fixtures/more/valid/more.json"))
        self.assertEqual((problem["expected"], problem["actual"]), (tool._sha256(b"a2!"), tool._sha256(b"a1!")))
        # The other order breaks at the other branch, with the same two.
        [bad] = self.trusted(b, a, self.c)["introduced"]
        self.assertEqual((bad["position"], bad["combination"]), (2, [b, a]))

        repair = self.commit({"tests/fixtures/more/valid/more.json": "a2!"}, self.merged(a, b))
        payload = self.trusted(a, b, repair)
        self.assertEqual(self.states(payload), ["clean", "clean", "incompatible", "clean"])
        self.assertEqual(payload["last_state"], "clean")

    def merged(self, *commits: str) -> str:
        self.git("checkout", "-q", "--detach", self.base)
        for commit in commits:
            self.git("merge", "-q", "--no-edit", commit)
        return self.git("rev-parse", "HEAD")

    def test_a_branch_that_is_broken_alone(self) -> None:
        broken = self.branch({"src/part_a.py": "A = 'a2'\n"})
        [bad] = self.trusted(self.c, broken)["introduced"]
        self.assertEqual((bad["position"], bad["combination"]), (2, [broken]))

    def test_what_the_base_already_had_wrong(self) -> None:
        base = self.branch({"docs/programme/walk.json": "old\n"})
        other = self.commit({"notes.md": "three\n"}, base)
        payload = self.trusted(other, base=base)
        [bad] = payload["introduced"]
        self.assertEqual((bad["position"], bad["candidate"], bad["combination"]), (0, None, []))
        self.assertEqual(self.states(payload), ["incompatible", "incompatible"])
        [problem] = payload["combinations"][1]["problems"]
        self.assertEqual((problem["kind"], problem["path"]), ("output_stale", "docs/programme/walk.json"))
        self.assertEqual((problem["expected"], problem["actual"]), (tool._sha256(b"b1\n"), tool._sha256(b"old\n")))

    def test_every_kind_of_wrong_generated_file(self) -> None:
        both = "tests/fixtures/both/valid/both.json"
        cases: tuple[tuple[dict[str, str | None], set[tuple[str, str | None, str | None]]], ...] = (
            ({both: None}, {("fixture_stale", both, None)}),
            ({"tests/fixtures/both/valid/extra.json": "x"},
             {("fixture_stale", "tests/fixtures/both/valid/extra.json", None)}),
            ({"tests/fixtures/nobody/valid/x.json": "x"},
             {("fixture_stale", "tests/fixtures/nobody/valid/x.json", None)}),
            ({"tests/gen/both.py": "raise ValueError('text that must not be repeated')\n"},
             {("generator_failed", None, "ValueError")}),
            ({"tests/gen/both.py": "import os\ndef build(): os._exit(0)\n"},
             {("generator_failed", None, "process_ended")}),
            ({"tests/gen/both.py": "import socket\ndef build(): socket.create_connection(('192.0.2.1', 9))\n"},
             {("generator_failed", None, "RuntimeError")}),
        )
        for files, expected in cases:
            with self.subTest(files=sorted(files)):
                payload = self.trusted(self.branch(files))
                found = {(p["kind"], p["path"], p["detail"]) for p in payload["combinations"][1]["problems"]}
                self.assertEqual(found, expected)
                self.assertNotIn("must not be repeated", str(payload))

    def test_a_generator_run_by_the_real_check_only(self) -> None:
        # Passes on its own, but not after another generator in one process, as tools/fixtures.py runs them.
        leaking = self.branch({
            "tests/gen/alone.py": "import part_a\ndef build():\n    part_a.B = 1\n    return {'valid/alone.json': b'alone'}\n",
            "tests/gen/zz.py": "import part_a\ndef build(): return {'valid/z.json': b'1' if hasattr(part_a, 'B') else b'0'}\n",
            "tests/fixtures/zz/valid/z.json": "0",
        })
        [bad] = self.trusted(leaking, jobs=4)["introduced"]
        self.assertEqual(bad["kinds"], ["fixture_check_failed"])


class Schemas(Small):
    LIMIT = "schemas/small/limit-1.0.0.json"

    def test_a_published_schema_never_changes(self) -> None:
        for files, kind in (({self.LIMIT: "50\n"}, "schema_changed"), ({self.LIMIT: None}, "schema_removed")):
            with self.subTest(kind):
                changed = self.branch(files)
                [bad] = self.check(changed)["introduced"]  # Seen without running anything.
                self.assertEqual((bad["kinds"], bad["combination"]), ([kind], [changed]))
        added = self.branch({"schemas/small/limit-1.1.0.json": "60\n"})
        self.assertEqual(self.trusted(added)["introduced"], [])
        # Not published on the base, so a later candidate may still change it.
        self.assertEqual(self.trusted(added, self.commit({"schemas/small/limit-1.1.0.json": "70\n"}, added))["introduced"], [])

    def test_an_invalid_schema(self) -> None:
        payload = self.trusted(self.branch({"schemas/small/other-1.0.0.json": "text\n"}))
        self.assertEqual(
            [(p["kind"], p["path"]) for p in payload["combinations"][1]["problems"]],
            [("schema_invalid", "schemas/small/other-1.0.0.json")],
        )

    def test_a_committed_record_that_the_combined_rules_refuse(self) -> None:
        stricter = self.branch({"tools/fixtures.py": SMALL["tools/fixtures.py"].replace("read_text())", "read_text()) - 20")})
        longer = self.branch({
            "tests/gen/long.py": "from part_a import A\ndef build(): return {'valid/long.json': A.encode() * 3}\n",
            "tests/fixtures/long/valid/long.json": "x" * 30, "src/part_a.py": "A = 'a1'\nLONG = 1\n",
        })
        payload = self.trusted(stricter, longer)
        kinds = {(p["kind"], p["path"], p["detail"]) for p in payload["combinations"][2]["problems"]}
        self.assertEqual(kinds, {
            ("fixture_stale", "tests/fixtures/long/valid/long.json", None),
            ("schema_incompatible", "tests/fixtures/long/valid/long.json", "got_too_large"),
        })


class Tests(Small):
    def test_every_prefix_reports_a_failure_that_later_recovers(self) -> None:
        path = "tests/test_extra.py"
        broken = self.branch({path: "import unittest\nclass Extra(unittest.TestCase):\n"
                              "    def test_value(self): self.fail()\n"})
        repaired = self.commit({path: "import unittest\nclass Extra(unittest.TestCase):\n"
                                "    def test_value(self): self.assertTrue(True)\n"}, on=broken)
        options = {"tests": (), "every_prefix": True, "jobs": 2}
        payload = self.trusted(broken, repaired, **options)
        self.assertEqual(self.states(payload), ["clean", "incompatible", "clean"])
        self.assertEqual([(problem["position"], problem["candidate"]) for problem in payload["introduced"]],
                         [(1, broken)])
        at = "2026-12-29T00:00:00Z"
        self.assertEqual(tool.seal_report(payload, at=at),
                         tool.seal_report(self.trusted(broken, repaired, **options), at=at))

    def test_hidden_tests_are_reported(self) -> None:
        branch = self.branch({"tests/test_extra.py": "import unittest\nclass Extra(unittest.TestCase):\n"
                              "    def test_value(self): self.fail()\n"
                              "    def test_value(self): self.assertTrue(True)\n"})
        payload = self.trusted(branch, tests=(), every_prefix=True)
        [problem] = payload["combinations"][1]["problems"]
        self.assertEqual((problem["kind"], problem["detail"]), ("test_failed", "overwritten_test"))

    def test_runner_integrity_failure_names_the_first_broken_prefix_in_default_mode(self) -> None:
        broken = self.branch({"tests/test_extra.py": "import unittest\nclass Extra(unittest.TestCase):\n"
                              "    def test_value(self): self.fail()\n"
                              "    def test_value(self): self.assertTrue(True)\n"})
        later = self.branch({"notes.md": "unrelated\n"})
        final = self.branch({"other.md": "also unrelated\n"})
        result = self.trusted(broken, later, final, tests=())
        self.assertEqual(result["last_state"], "incompatible")
        [introduced] = result["introduced"]
        self.assertEqual((introduced["position"], introduced["candidate"]), (1, broken))
        [problem] = result["combinations"][1]["problems"]
        self.assertEqual((problem["kind"], problem["detail"]), ("test_failed", "overwritten_test"))

    def test_test_timeout_is_reported_at_the_prefix(self) -> None:
        branch = self.branch({"tests/test_extra.py": "import time, unittest\nclass Extra(unittest.TestCase):\n"
                              "    def test_value(self): time.sleep(20)\n"})
        payload = self.trusted(branch, tests=(), every_prefix=True, test_timeout=2)
        [problem] = payload["combinations"][1]["problems"]
        self.assertEqual((problem["kind"], problem["detail"]), ("test_failed", "timeout"))

    def test_a_failure_is_traced_to_the_first_combination(self) -> None:
        a = self.branch({"src/part_a.py": "A = 'a2'\n", "tests/fixtures/both/valid/both.json": "a2b1"})
        c = self.branch({"notes.md": "two\n"})
        b = self.commit({"src/part_b.py": "B = 'b2'\n", "docs/programme/walk.json": "b2\n",
                         "tests/fixtures/both/valid/both.json": "a2b2"}, a)
        self.assertEqual(self.trusted(a, b, c)["introduced"], [])
        for tests in ((), ("test_small",)):
            payload = self.trusted(a, b, c, tests=tests)
            [bad] = payload["introduced"]
            self.assertEqual((bad["position"], bad["kinds"]), (2, ["test_failed"]))
            [problem] = payload["combinations"][2]["problems"]
            self.assertEqual(problem["detail"], "test_small.Small")
            self.assertEqual(payload["last_state"], "incompatible")

    def test_a_test_that_did_not_exist_before(self) -> None:
        new = self.branch({"tests/test_new.py": "import unittest\nclass New(unittest.TestCase):\n    def test_no(self): self.fail()\n"})
        payload = self.trusted(self.branch({"notes.md": "two\n"}), new, tests=())
        self.assertEqual([item["position"] for item in payload["introduced"]], [2])


class Merging(Small):
    def test_a_conflict_is_not_a_test_failure(self) -> None:
        one, two = (self.branch({"src/part_a.py": f"A = '{text}'\n"}) for text in ("x", "y"))
        other = self.branch({"notes.md": "two\n"})
        payload = self.check(other, one, two, other)
        self.assertEqual([item["state"] for item in payload["candidates"]],
                         ["merged", "merged", "conflict", "not_reached"])
        self.assertEqual(payload["last_state"], "not_reached")
        [bad] = payload["introduced"]
        self.assertEqual((bad["kinds"], bad["combination"]), (["merge_conflict"], [one, two]))
        [problem] = payload["combinations"][3]["problems"]
        self.assertEqual((problem["path"], payload["combinations"][3]["tree"]), ("src/part_a.py", None))

    def test_commits_that_are_already_there(self) -> None:
        first = self.branch({"notes.md": "two\n"})
        second = self.commit({"notes.md": "three\n"}, first)
        payload = self.trusted(self.base, second, first, second)
        self.assertEqual(
            [(item["state"], item["covered_by"], item["new_commits"]) for item in payload["candidates"]],
            [("in_base", self.base, 0), ("merged", None, 2), ("already_merged", second, 0),
             ("already_merged", second, 0)],
        )
        self.assertEqual(self.states(payload), ["clean"] * 5)

    def test_trees_equal_a_real_merge(self) -> None:
        one, two = self.branch({"notes.md": "two\n"}), self.branch({"other.md": "x\n"})
        payload = self.check(one, two)
        self.git("checkout", "-q", "--detach", self.base)
        for commit in (one, two):
            self.git("merge", "-q", "--no-ff", "--no-edit", commit)
        self.assertEqual(payload["combinations"][2]["tree"], self.git("rev-parse", "HEAD^{tree}"))


class Refusals(Small):
    def test_only_exact_commits(self) -> None:
        self.git("tag", "-a", "-m", "synthetic", "named")
        for name in ("main", "HEAD", self.base[:12], self.base.upper(), "--all", "", self.base + "\n"):
            self.rejected("moving_reference", name)
            self.rejected("moving_reference", self.base, base=name)
        self.rejected("commit_missing", "0" * 40)
        self.rejected("not_a_commit", self.git("rev-parse", "named"))
        self.rejected("not_a_commit", self.git("rev-parse", "HEAD^{tree}"))
        self.rejected("candidate_count")
        self.rejected("candidate_count", *[self.base] * 65)
        self.rejected("tests_need_trust", self.base, tests=())

    def test_incomplete_and_unrelated_histories(self) -> None:
        later = self.commit({"notes.md": "two\n"}, self.base)
        self.git("checkout", "-q", "--orphan", "separate")
        orphan = self.commit({"notes.md": "three\n"})
        self.rejected("unrelated_history", orphan)
        blob = self.git("rev-parse", f"{later}:notes.md")
        for setting in ("extensions.partialclone", "remote.origin.promisor"):
            self.git("config", setting, "true")
            self.rejected("history_incomplete", later)
            self.git("config", "--unset", setting)
        (self.repository / ".git/objects" / blob[:2] / blob[2:]).unlink()
        self.rejected("history_incomplete", later)

    def test_a_shallow_clone(self) -> None:
        later = self.commit({"notes.md": "two\n"}, self.base)
        self.git("branch", "later", later)
        shallow = self.place / "shallow"
        self.git("clone", "-q", "--depth", "1", "--branch", "later", f"file://{self.repository}", str(shallow))
        self.repository = shallow
        self.rejected("history_incomplete", later, base=later)

    def test_replaced_objects_do_not_count(self) -> None:
        good, bad = self.branch({"notes.md": "two\n"}), self.branch({"src/part_a.py": "A = 'zz'\n"})
        tree = self.git("rev-parse", f"{good}^{{tree}}")
        self.git("replace", good, bad)
        self.assertEqual(self.check(good)["combinations"][1]["tree"], tree)


class Untouched(Small):
    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.repository)): p.read_bytes() for p in self.repository.rglob("*") if p.is_file()}

    def test_the_source_keeps_every_byte(self) -> None:
        a = self.branch(CHANGE_A)
        broken = self.branch({"src/part_b.py": "B = 'b3'\n"})
        self.git("checkout", "-q", "main")
        (self.repository / "notes.md").write_text("unsaved work\n")
        (self.repository / "new.txt").write_text("untracked\n")
        self.git("add", "new.txt")
        before = self.snapshot()  # The whole .git folder too: objects, index, references, worktrees.
        self.trusted(a, broken, tests=())
        self.check(a, broken)
        self.assertEqual(self.snapshot(), before)

    def test_a_plan_runs_no_code_from_a_commit(self) -> None:
        proof = self.place / "proof"
        line = f"open({str(proof)!r}, 'w').close()\n"
        hostile = self.branch({name: line + SMALL[name] for name in SMALL if name.endswith(".py")} | {
            "tests/gen/new.py": line, ".gitattributes": "* filter=run merge=run\n",
            "conftest.py": line, "sitecustomize.py": line,
        })
        for name in ("filter.run.smudge", "filter.run.clean", "merge.run.driver"):
            self.git("config", name, f"touch {proof}")
        hook = self.repository / ".git/hooks/post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch {proof}\n")
        hook.chmod(0o755)
        proof.unlink(missing_ok=True)
        payload = self.check(hostile, hostile)
        self.assertEqual((payload["mode"], self.states(payload)), ("plan", ["not_checked"] * 3))
        self.assertFalse(proof.exists())

    def test_no_secret_reaches_the_code(self) -> None:
        seen = self.branch({
            "tests/gen/both.py": "import os\ndef build(): return {'valid/both.json': b'a1b1' + b'!' * ('GH_TOKEN' in os.environ)}\n"})
        with mock.patch.dict(os.environ, {"GH_TOKEN": "synthetic"}):
            self.assertEqual(self.trusted(seen)["introduced"], [])

    def test_two_runs_give_the_same_report(self) -> None:
        candidates = (self.branch(CHANGE_A), self.branch({"src/part_b.py": "B = 'b3'\n"}))
        self.assertEqual(self.trusted(*candidates, jobs=1), self.trusted(*candidates, jobs=4))


class Interrupted(Small):
    SLOW = "import time, pathlib\ndef build():\n    pathlib.Path({!r}).touch()\n    time.sleep(60)\n"

    def start(self) -> subprocess.Popen[str]:
        started = self.place / "started"
        started.unlink(missing_ok=True)
        slow = self.branch({"tests/gen/both.py": self.SLOW.format(str(started))})
        child = subprocess.Popen(
            [sys.executable, str(TOOL), "--repository", str(self.repository), "--base", self.base,
             "--candidate", slow, "--trusted"],
            env={**os.environ, "TMPDIR": str(self.temporary)}, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True,
        )
        self.addCleanup(child.stdout.close)  # type: ignore[union-attr]
        self.addCleanup(child.kill)
        deadline = time.monotonic() + 30
        while not started.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        return child

    def running(self) -> list[str]:
        found = []
        for path in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                found += [path.read_text()] if str(self.temporary) in path.read_text() else []
            except OSError:
                continue
        return found

    def test_a_signal_leaves_nothing_behind(self) -> None:
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number):
                child = self.start()
                child.send_signal(number)
                self.assertEqual(child.wait(30), 130)
                self.assertEqual(list(self.temporary.iterdir()), [])
                if sys.platform == "linux":
                    self.assertEqual(self.running(), [])

    def test_the_next_run_cleans_up_after_a_kill(self) -> None:
        child = self.start()
        child.kill()
        child.wait()
        deadline = time.monotonic() + 30
        while sys.platform == "linux" and self.running():  # Its processes end by themselves.
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        [left] = self.temporary.iterdir()
        self.assertTrue((left / "rehearsal").exists())
        self.check(self.base)  # Asserts that nothing is left.

    def test_a_live_run_and_other_files_are_not_cleaned(self) -> None:
        with tool._workspace() as place:
            foreign = self.temporary / (tool.PREFIX + "without-a-lock")
            foreign.mkdir()
            link = self.temporary / (tool.PREFIX + "link")
            link.symlink_to(self.repository)
            tool._sweep()
            self.assertTrue(place.path.exists() and foreign.exists() and self.repository.exists())
            foreign.rmdir()
            link.unlink()

    def test_too_slow(self) -> None:
        slow = self.branch({"tests/gen/both.py": self.SLOW.format(str(self.place / "started"))})
        with mock.patch.object(tool, "TIMEOUT", 2):
            payload = self.trusted(slow)
        self.assertIn(("generator_failed", "timeout"),
                      {(p["kind"], p["detail"]) for p in payload["combinations"][1]["problems"]})


class Caching(Small):
    """The cache may save work. It may never save a check."""

    def setUp(self) -> None:
        super().setUp()
        self.cache = self.place / "cache"
        self.probed: list[str] = []
        original = tool.Checks._probe

        def count(checks: Any, folder: Path, names: Any) -> Any:
            self.probed += names
            return original(checks, folder, names)

        self.enterContext(mock.patch.object(tool.Checks, "_probe", count))

    def run_cached(self, *candidates: str, **options: Any) -> tuple[dict[str, Any], list[str]]:
        self.probed.clear()
        payload = self.trusted(*candidates, cache=self.cache, **options)
        return payload, sorted(self.probed)

    def test_the_last_combination_is_always_run(self) -> None:
        note = self.branch({"notes.md": "two\n"})
        official = []
        original = tool.Checks.official
        with mock.patch.object(tool.Checks, "official", lambda checks, commit: official.append(commit) or original(checks, commit)):
            first, _ = self.run_cached(note)
            second, probed = self.run_cached(note)
        self.assertEqual(len(official), 2)
        self.assertEqual(probed, [tool.WALK])  # Only for the last. The base was reused.
        self.assertEqual(first, second)  # The report does not depend on the cache.

    def test_a_stale_file_is_found_with_a_full_cache(self) -> None:
        # Only the fixture changes, so what the generators make is known. What is on disk is read every time.
        stale = self.branch({"tests/fixtures/both/valid/both.json": "wrong"})
        after = self.commit({"notes.md": "two\n"}, stale)
        self.run_cached(self.branch({"notes.md": "one more\n"}))
        for _ in range(2):
            payload, probed = self.run_cached(stale, after)
            self.assertEqual(self.states(payload), ["clean", "incompatible", "incompatible"])
            self.assertIn("both", probed)  # A failure is never reported from memory.

    def test_a_wrong_answer_in_the_cache_cannot_accuse(self) -> None:
        note = self.branch({"notes.md": "two\n"})
        wrong = {"files": {"tests/fixtures/both/valid/both.json": {"digest": tool._sha256(b"zz"), "problem": None}},
                 "error": None, "reusable": True}
        original = tool.Cache.get
        with mock.patch.object(tool.Cache, "get", lambda cache, key: {**original(cache, key), "both": wrong}):
            self.assertEqual(self.states(self.run_cached(note)[0]), ["clean", "clean"])

    def test_every_input_changes_the_key(self) -> None:
        cache = tool.Cache(None)
        with tool._workspace() as place:
            repository = tool.Repository(self.repository, place.path)
            key = cache.key(repository.files(self.base))
            for name in SMALL:
                changed = self.commit({name: SMALL[name] + "\n"}, self.base)
                with self.subTest(name):
                    same = cache.key(repository.files(changed)) == key
                    self.assertEqual(same, bool(tool.UNRELATED.match(name)))
            renamed = self.commit({"src/part_a.py": None, "src/part_z.py": SMALL["src/part_a.py"]}, self.base)
            self.assertNotEqual(cache.key(repository.files(renamed)), key)
        with mock.patch.object(tool.metadata, "distributions", lambda: []):
            self.assertNotEqual(tool.Cache(None)._fixed, cache._fixed)

    def test_a_generator_that_reads_something_unrelated_is_not_stored(self) -> None:
        for body in (
            "open(R / 'notes.md').read()", "sorted((R / 'tests/fixtures').rglob('*'))",
            "subprocess.run(['true'])", "list((R / 'tests').glob('test_*.py'))[0].read_text()",
        ):
            with self.subTest(body):
                base = self.branch({"tests/gen/both.py":
                    "import subprocess\nfrom pathlib import Path\nR = Path(__file__).parents[2]\n"
                    f"def build():\n    {body}\n    return {{'valid/both.json': b'a1b1'}}\n"})
                note = self.commit({"notes.md": body}, base)
                self.run_cached(note, base=base)
                _, probed = self.run_cached(note, base=base)
                self.assertIn("both", probed)

    def test_a_damaged_or_edited_entry_is_ignored(self) -> None:
        stale = self.branch({"tests/fixtures/both/valid/both.json": "wrong"})
        after = self.commit({"notes.md": "two\n"}, stale)
        self.run_cached(after)
        [entry] = self.cache.iterdir()
        good = entry.read_bytes()
        for bad in (b"", b"{}", b"[]", good[:-9], good.replace(tool._sha256(b"a1b1").encode(), tool._sha256(b"wrong").encode())):
            entry.write_bytes(bad)
            self.assertEqual(self.states(self.run_cached(stale, after)[0]), ["clean", "incompatible", "incompatible"])


class CommandLine(Small):
    def run_tool(self, *arguments: str) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, str(TOOL), "--repository", str(self.repository), *arguments],
            capture_output=True, text=True, check=False, env={**os.environ, "TMPDIR": str(self.temporary)},
        )
        return done.returncode, done.stdout

    def test_exit_codes_and_the_sealed_report(self) -> None:
        import json

        good, bad = self.branch({"notes.md": "two\n"}), self.branch({"src/part_a.py": "A = 'a2'\n"})
        written = self.place / "report.json"
        cases = (
            (("--base", self.base, "--candidate", good, "--trusted"), 0, "combinations_clean"),
            (("--base", self.base, "--candidate", bad, "--trusted"), 1, "combination_incompatible"),
            (("--base", self.base, "--candidate", bad), 0, "plan_only"),
        )
        for arguments, code, reason in cases:
            with self.subTest(reason):
                self.assertEqual(self.run_tool(*arguments, "--report", str(written))[0], code)
                record = json.loads(written.read_bytes())
                verify(record)
                self.assertEqual(record["envelope"]["decision"]["reasons"], [reason])
                self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        code, output = self.run_tool("--base", "main", "--candidate", good)
        self.assertEqual((code, output), (2, "REFUSED moving_reference\n"))


if __name__ == "__main__":
    unittest.main()
