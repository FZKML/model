"""A pull request's evidence counts for one exact patch only (#26).

Written by the collector's author. The independent cases of #27 run here too, but what they show
counts only once the verifier's own adapter passes these arguments.
"""

import os
import subprocess
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ci_collector import Patch, patch, scope
from ci_controls.interface import Refused, Subject
from ci_controls.matrix import run
from fzkml_common import ContractError, Record, canonical, load, seal
from gen.ci_event import CI, COMMIT, CPU
from gen.ci_receipt import AFTER, World
from support import ContractTest, digest
from test_ci_receipt import Accepts

BASE = "d" * 40
SAME = Patch("FZKML/fzkml", BASE, COMMIT, digest("9"))


class Binding(ContractTest):
    def setUp(self) -> None:
        self.world = World(CPU, "pull_request")
        self.receipt = self.world.collect()[0]

    def decide(self, receipt: Record | None = None, **options: Any) -> Record:
        receipt = receipt or self.receipt
        return self.world.decide(receipt, **{"acceptance": Accepts(receipt), **options})

    def ends(self, *reasons: str, **options: Any) -> None:
        decision = self.decide(**options)["envelope"]["decision"]
        self.assertEqual((decision["outcome"], decision["reasons"]), ("NO_DECISION", sorted(reasons)))

    def test_the_exact_patch_and_scope(self) -> None:
        record = self.decide()
        self.assertEqual(record["envelope"]["decision"]["outcome"], "PASS")
        self.assertEqual(record["payload"]["subject"], {
            "repository": "FZKML/fzkml", "base": BASE, "head": COMMIT, "patch": digest("9"),
            "scope": scope(self.receipt["payload"])})
        renamed = SAME._replace(repository="fzkml/FZKML")  # GitHub names ignore case.
        self.assertEqual(self.decide(tested_patch=renamed)["envelope"]["decision"]["outcome"], "PASS")

    def test_nothing_is_assumed(self) -> None:
        self.ends("tested_patch_unknown", tested_patch=None)
        self.ends("current_patch_unknown", current_patch=None)
        self.ends("scope_unknown", expected_scope=None)
        self.assertIsNone(self.decide(tested_patch=None)["payload"]["subject"]["patch"])
        self.ends("head_freshness_unknown", current_head=None)
        self.ends("base_freshness_unknown", current_base=None)

    def test_a_changed_diff(self) -> None:
        self.ends("stale_patch", current_patch=SAME._replace(digest=digest("8")))

    def test_a_patch_of_something_else(self) -> None:
        for field, value in (("repository", "FZKML/fzkml-os"), ("base", "c" * 40), ("head", "c" * 40)):
            other = SAME._replace(**{field: value})
            self.ends("patch_of_another_subject", tested_patch=other)
            self.assertIsNone(self.decide(tested_patch=other)["payload"]["subject"]["patch"])
            self.ends("patch_of_another_subject", current_patch=other)
        # The same diff on a new push or base is still another subject.
        self.ends("stale_head", current_head="c" * 40)
        self.ends("stale_base", current_base="c" * 40)

    def test_names_that_move_are_refused(self) -> None:
        for change in ({"head": "main"}, {"base": "b" * 8}, {"digest": "sha256:0"}, {"head": COMMIT + "\n"},
                       {"base": BASE.upper()}):
            for argument in ("tested_patch", "current_patch"):
                self.refused("moving_reference", self.decide, **{argument: SAME._replace(**change)})

    def test_a_failure_stays_a_failure(self) -> None:
        self.world.attempts.clear()
        self.world.attempt("failure", proof="failure")
        receipt = self.world.collect()[0]
        decision = self.decide(receipt, tested_patch=None, expected_scope=None)["envelope"]["decision"]
        self.assertEqual(decision["outcome"], "FAIL")

    def test_scope(self) -> None:
        def made(contract: Any, event: str = "pull_request", **jobs: Any) -> str:
            world = World(contract, event)
            world.attempts.clear()
            world.attempt(**jobs)
            return scope(world.collect()[0]["payload"])

        fewer, push = made(CPU, proof="skipped"), made(CPU, "push")
        edited = made({**CPU, "workflow": {**CPU["workflow"], "blob": "0" * 40}})
        self.assertEqual(len({made(CPU), fewer, push, edited, made(CI)}), 5)
        self.assertEqual(made(CPU), made(CPU, proof="failure"))  # What ran, not how it ended.
        self.ends("scope_changed", expected_scope=fewer)
        self.ends("scope_changed", expected_scope=push)
        pushed = World(CPU)
        receipt = pushed.collect()[0]
        decision = pushed.decide(receipt, acceptance=Accepts(receipt), expected_scope=fewer)["envelope"]["decision"]
        self.assertEqual((decision["outcome"], decision["reasons"]), ("NO_DECISION", ["scope_changed"]))

    def test_a_push_has_no_patch(self) -> None:
        world = World(CPU)
        receipt = world.collect()[0]
        record = world.decide(receipt, acceptance=Accepts(receipt), expected_scope=None, tested_patch=SAME)
        self.assertEqual(record["envelope"]["decision"]["outcome"], "PASS")
        self.assertEqual((record["payload"]["subject"]["base"], record["payload"]["subject"]["patch"]), (None, None))

    def test_decisions_written_before_this_version_still_load(self) -> None:
        payload = {key: value for key, value in self.decide()["payload"].items() if key != "subject"}
        old = seal(
            kind="ci_receipt.decision", subject_id="synthetic:old", payload={**payload, "schema_version": "1.0.0"},
            purpose="evidence", actor={"id": "synthetic:tool", "role": "producer"}, policy_epoch=0,
            created_at=AFTER, outcome="NO_DECISION", reasons=["synthetic"], invalidated_by=["synthetic"],
        )
        self.assertEqual(load(canonical(old)), old)

    def test_independent_cases(self) -> None:
        name = "example/synthetic"

        class Collector(Subject):
            def bind(self, reviewed: Mapping[str, str], current: Mapping[str, str]) -> None:
                world = World({**CPU, "repository": name}, "pull_request")
                tested, now = (Patch(name, item["base"], item["head"], item["patch"]) for item in (reviewed, current))
                world.pull_requests[0].update(base={"sha": "e" * 40})
                get = world.get

                def renamed(path: str, params: Mapping[str, str]) -> Any:
                    # The synthetic GitHub always runs COMMIT. Here the run is for the reviewed head.
                    answer = get(path.replace(reviewed["head"], COMMIT), params)
                    return answer._replace(body=_swap(answer.body, {COMMIT: reviewed["head"], "e" * 40: reviewed["base"]}))

                world.get = renamed  # type: ignore[method-assign]
                try:
                    receipt = world.collect()[0]
                    decision = world.decide(
                        receipt, current_head=current["head"], current_base=current["base"], tested_patch=tested,
                        current_patch=now, acceptance=Accepts(receipt))
                except ContractError:
                    raise Refused from None
                if decision["envelope"]["decision"]["outcome"] != "PASS":
                    raise Refused

        for case in run(Collector(), ["c12"])[0]["cases"]:
            self.assertEqual(case["status"], "PASSED", case["id"])


def _swap(value: Any, names: Mapping[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _swap(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [_swap(item, names) for item in value]
    return names.get(value, value) if isinstance(value, str) else value


class FromGit(ContractTest):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")
        self.first = self.commit("start", {"a.txt": "one\n", "b.txt": "b\n"})

    def git(self, *arguments: str) -> str:
        who = {f"GIT_{role}_{field}": value for role in ("AUTHOR", "COMMITTER") for field, value in
               (("NAME", "synthetic"), ("EMAIL", "synthetic@example.invalid"), ("DATE", "2030-01-02T00:00:00Z"))}
        return subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True, text=True,
                              env={"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", **who}).stdout.strip()

    def commit(self, message: str, files: Mapping[str, str | None], start: str | None = None) -> str:
        if start:
            self.git("checkout", "-q", "--detach", start)
        for name, text in files.items():
            if text is None:
                (self.repo / name).unlink()
            else:
                (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def digest(self, base: str, head: str) -> str:
        return patch(self.repo, "example/synthetic", base, head).digest

    def test_every_change_changes_the_digest(self) -> None:
        heads = [
            self.commit("x", files, self.first) for files in (
                {}, {"a.txt": "two\n"}, {"a.txt": "two \n"}, {"a.txt": None}, {"c.txt": "one\n"}, {"a.txt": None, "c.txt": "one\n"},
                {"b.txt": "two\n"})
        ]
        self.git("checkout", "-q", "--detach", self.first)
        (self.repo / "a.txt").chmod(0o755)
        heads.append(self.commit("mode", {}))
        self.assertEqual(len({self.digest(self.first, head) for head in heads}), len(heads))

    def test_same_content_in_another_commit(self) -> None:
        one, two = (self.commit(name, {"a.txt": "two\n"}, self.first) for name in ("one", "two"))
        self.assertNotEqual(one, two)
        self.assertEqual(self.digest(self.first, one), self.digest(self.first, two))
        self.assertNotEqual(patch(self.repo, "example/synthetic", self.first, one),
                            patch(self.repo, "example/synthetic", self.first, two))

    def test_starts_at_the_merge_base(self) -> None:
        head = self.commit("topic", {"a.txt": "two\n"}, self.first)
        moved = self.commit("main moved", {"b.txt": "other\n"}, self.first)
        self.assertEqual(self.digest(self.first, head), self.digest(moved, head))

    def test_settings_do_not_change_it(self) -> None:
        head = self.commit("topic", {"a.txt": None, "c.txt": "one\n"}, self.first)
        before = self.digest(self.first, head)
        for name, value in (("diff.renames", "copies"), ("core.abbrev", "7"), ("diff.external", "false"),
                            ("diff.noprefix", "true"), ("core.quotePath", "false")):
            self.git("config", name, value)
        self.assertEqual(self.digest(self.first, head), before)
        self.git("replace", head, self.first)
        self.assertEqual(self.digest(self.first, head), before)

    def test_refusals(self) -> None:
        head = self.commit("topic", {"a.txt": "two\n"}, self.first)
        for base in ("main", head[:12], "HEAD"):
            self.refused("moving_reference", self.digest, base, head)
        self.refused("git_failed", self.digest, "e" * 40, head)
        self.refused("not_a_commit", self.digest, self.git("rev-parse", f"{head}^{{tree}}"), head)
        self.git("checkout", "-q", "--orphan", "alone")
        alone = self.commit("alone", {"z": "z"})
        self.refused("git_failed", self.digest, self.first, alone)  # No common history.
        other = self.commit("other", {"b.txt": "x\n"}, self.first)
        tree = self.git("rev-parse", f"{head}^{{tree}}")
        crossed = [self.git("commit-tree", tree, "-m", name, "-p", first, "-p", second)
                   for name, first, second in (("l", head, other), ("r", other, head))]
        self.refused("ambiguous_merge_base", self.digest, *crossed)
        (self.repo / ".git/shallow").write_text(head + "\n")
        self.refused("history_incomplete", self.digest, head, head)
        (self.repo / ".git/shallow").unlink()
        with open(os.fsencode(self.repo) + b"/\xff", "w"):
            pass
        self.refused("path_not_utf8", self.digest, self.first, self.commit("bytes", {}, None))


if __name__ == "__main__":
    unittest.main()
