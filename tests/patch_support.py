"""Disposable synthetic Git repositories and repairs. No code in them is ever run."""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from broker_support import LIMITS, REPOSITORY, ceiling
from fzkml_common import Record, canonical, seal
from patches import Change, Repairs, Worktree
from support import digest
from trust_support import T0, T1
from worker_support import WorkerWorld

FILES = {
    "src/sum.py": b"def add(a, b):\n    return a - b\n",
    "src/other.py": b"VALUE = 1\n",
    "tests/test_sum.py": b"from src.sum import add\n",
    "docs/crlf.txt": b"one\r\ntwo\r\n",
    ".gitattributes": b"*.txt text eol=lf\n*.py ident filter=synthetic\n",
    ".gitignore": b"*.log\n",
    ".github/workflows/checks.yml": b"name: checks\n",
    "requirements.txt": b"synthetic==1\n",
    "data.bin": bytes(range(256)),
}
FIXED = b"def add(a, b):\n    return a + b\n"
_DATE = "2030-01-01T00:00:00Z"


def run_git(repository: Path, *arguments: str, data: bytes = b"") -> str:
    environment = {
        "PATH": os.environ["PATH"], "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid", "GIT_AUTHOR_DATE": _DATE,
        "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid", "GIT_COMMITTER_DATE": _DATE,
    }
    done = subprocess.run(["git", "-C", str(repository), *arguments], input=data, capture_output=True, env=environment, check=True)
    return done.stdout.decode().strip()


def make_repository(path: Path, files: dict[str, bytes] = FILES, links: dict[str, str] | None = None) -> str:
    """Commit exact blobs without passing through attributes or filters. Returns the commit."""
    path.mkdir(parents=True)
    run_git(path, "init", "-q", "-b", "main")
    entries = [("100644", name, content) for name, content in files.items()]
    entries += [("120000", name, target.encode()) for name, target in (links or {}).items()]
    for mode, name, content in entries:
        blob = run_git(path, "hash-object", "-w", "--stdin", data=content)
        run_git(path, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{name}")
    run_git(path, "commit", "-q", "-m", "synthetic base")
    # A bare repository has no working files that could be dirty.
    run_git(path, "config", "core.bare", "true")
    return run_git(path, "rev-parse", "HEAD")


class PatchWorld(WorkerWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:", directory: str | None = None, **repository: Any) -> None:
        super().__init__(store, ledger, directory)
        self.source = self.directory.parent / "source"
        if not self.source.exists():
            make_repository(self.source, **repository)
        self.base = run_git(self.source, "rev-parse", "HEAD")
        self.heads[REPOSITORY] = self.base
        self.repairs = Repairs(self.broker, self.directory.parent / "patches", {REPOSITORY: self.source})

    def write_lease(self, *paths: str, who: str = "writer", **changes: Any) -> str:
        return self.lease(who, write=True, paths=list(paths or ("src",)), base_sha=self.base,
                          **{"budget": {**LIMITS, "actions": 50}, **changes})

    def worktree(self, *paths: str, **changes: Any) -> Worktree:
        return self.repairs.open(self.write_lease(*paths, **changes), T1)

    def permit(self, worktree: Worktree, change: Change, **changes: Any) -> Record:
        """The broker's answer to the agent proposing exactly this change."""
        decision = self.patch(worktree.lease_id, **{
            "subject": change.digest, "paths": change.paths, "ceiling": ceiling(output_bytes=len(change.diff)), **changes,
        })
        return decision.receipt

    def evidence(self, tree: str, outcomes: dict[str, str], **changes: Any) -> tuple[bytes, Record]:
        """A mock worker run that returns this evidence. Nothing is tested by it."""
        record = seal(
            kind="repair.evidence", subject_id="synthetic:evidence", purpose="evidence",
            payload={
                "schema_version": "1.0.0", "tree": tree, "fixture": digest("1"), "toolchain": digest("2"),
                "environment": digest("3"), "command": "test", "log": digest("5"),
                "tests": [{"id": name, "outcome": outcome} for name, outcome in sorted(outcomes.items())],
                "failure_signature": digest("4") if "failed" in outcomes.values() else None, **changes,
            },
            actor={"id": "worker:mock", "role": "producer"}, policy_epoch=self.store.epoch, created_at=T0,
        )
        output = canonical(record)
        self.backend.script = lambda workspace, step: (workspace / "output" / "evidence.json").write_bytes(output)
        job = self.job(outputs=[{"name": "evidence.json", "kind": "repair.evidence", "max_bytes": 4096}])
        lease = self.lease("second", operations=["run_worker"], worker_profile="testing", budget=LIMITS)
        decision = self.act(lease, "second", operation="run_worker", paths=[], subject=job["envelope"]["digest"],
                            ceiling=ceiling(cpu_seconds=60, output_bytes=4096)).receipt
        outcome = self.go(job, decision=decision)
        return outcome.outputs["evidence.json"], outcome.record

    def before_and_after(self, change: Change, **after: Any) -> dict[str, tuple[bytes, Record]]:
        return {
            "before": self.evidence(change.base_tree, {"test_add": "failed", "test_other": "passed"}),
            "after": self.evidence(change.new_tree, {"test_add": "passed", "test_other": "passed"}, **after),
        }

    def submit(self, worktree: Worktree, **changes: Any) -> tuple[Record, bytes]:
        change = self.repairs.capture(worktree)
        options: dict[str, Any] = {
            "targets": ["test_add"], "test_map": {path: ["test_add"] for path in change.paths},
            "limitations": ["Synthetic run on a mock worker"], "now": T1, **changes,
        }
        if "before" not in options:
            options = {**self.before_and_after(change), **options}
        if "decision" not in options:
            options["decision"] = self.permit(worktree, change)
        return self.repairs.submit(worktree, options.pop("decision"), **options)

    def repaired(self, edit: Callable[[Path], object] | None = None, **changes: Any) -> tuple[Worktree, Record, bytes]:
        worktree = self.worktree()
        (edit or (lambda files: (files / "src/sum.py").write_bytes(FIXED)))(worktree.files)
        record, diff = self.submit(worktree, **changes)
        return worktree, record, diff

    def approve(self, action: str, resource: dict[str, str], by: str = "reviewer", **changes: Any) -> Any:
        return self.review(by, action=action, resource=resource, **changes)
