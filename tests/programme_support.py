"""An invented programme: exported pages, and a small real git history to check them against."""

import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from fzkml_common import Record
from programme_status import Repository, build, capture, seal_plan
from support import NOW

NAME = "synthetic.invalid/programme"


def entry(issue: int, **changes: Any) -> dict[str, Any]:
    return {
        "issue": issue, "original": True, "title": f"Invented issue {issue}", "exists": "Invented code", "blocker": None,
        "next_action": "Review it", "owner_role": "independent_reviewer", "depends_on": [],
        "implementation": "none", "waits_for": ["review"], "decisions": [], "real_evidence": None, **changes,
    }


def plan(issues: Iterable[int] = (1, 2), replacements: Iterable[tuple[int, int]] = (), as_of: str = NOW,
         decisions: Iterable[tuple[int, str]] = (), **changes: Any) -> Record:
    return seal_plan({
        "schema_version": "1.1.0", "as_of": as_of, "issues": [entry(number, **changes) for number in issues],
        "replacements": [{"pull": old, "by": new} for old, new in replacements],
        "decisions": [{"decision": number, "title": f"Invented decision {number}", "state": state} for number, state in decisions],
    })


class History:
    """A temporary repository with a ``main`` branch. Every commit has a fixed time."""

    def __init__(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.git("init", "-q", "-b", "main")
        self.commit("start.txt", "start")

    def close(self) -> None:
        self.folder.cleanup()

    def git(self, *arguments: str) -> str:
        identity = ("-c", "user.name=synthetic", "-c", "user.email=synthetic@example.invalid", "-c", "commit.gpgsign=false")
        done = subprocess.run(
            ["git", *identity, "-C", str(self.root), *arguments], check=True, capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_AUTHOR_DATE": "2030-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2030-01-01T00:00:00Z"},
        )
        return done.stdout.strip()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def commit(self, path: str, text: str) -> str:
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", f"change {path}")
        return self.head()

    def branch(self, name: str, *files: tuple[str, str], start: str = "main") -> str:
        """A branch with one commit for each file. Leaves ``main`` checked out."""
        self.git("checkout", "-q", "-b", name, start)
        for path, text in files:
            self.commit(path, text)
        head = self.head()
        self.git("checkout", "-q", "main")
        return head

    def squash(self, name: str) -> str:
        """GitHub's "squash and merge": one new commit on ``main`` with all changes of the branch."""
        self.git("merge", "-q", "--squash", name)
        self.git("commit", "-q", "-m", f"squash {name}")
        return self.head()

    def merge(self, name: str, into: str = "main") -> str:
        self.git("checkout", "-q", into)
        self.git("merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        merged = self.head()
        self.git("checkout", "-q", "main")
        return merged


class Programme:
    """What GitHub would export. Issues 1 and 2 exist; each pull request takes the next number."""

    def __init__(self, issues: int = 2) -> None:
        self.history = History()
        self.issues = [{"number": number, "state": "open", "is_pull": False} for number in range(1, issues + 1)]
        self.pulls: list[dict[str, Any]] = []
        self.checks: dict[str, str] = {}
        self.conflicts: dict[int, bool | None] = {}

    def close(self) -> None:
        self.history.close()

    def pull(self, head: str, merge: str | None = None, *, issue: int = 1, base: str = "main", state: str = "closed") -> int:
        number = len(self.issues) + len(self.pulls) + 1
        self.pulls.append({
            "number": number, "state": state, "merged": merge is not None, "base": base, "head": head,
            "merge_commit": merge, "links": [issue],
        })
        self.checks[head] = "PASSED"
        return number

    def merged(self, name: str, *files: tuple[str, str], issue: int = 1) -> int:
        """A normal pull request, merged into ``main``."""
        head = self.history.branch(name, *files)
        return self.pull(head, self.history.merge(name), issue=issue)

    def snapshot(self, written: Record, **changes: Any) -> Record:
        base = changes.pop("base", self.history.head())
        self.checks.setdefault(base, "PASSED")
        exports = {"issues": self.issues, "pulls": self.pulls, "checks": self.checks, "conflicts": self.conflicts}
        options = {"name": NAME, "branch": "main", "base": base, "captured_at": NOW, "plan": written, **changes}
        return capture(exports, options.pop("repository", None) or Repository(self.history.root), **options)

    def report(self, written: Record | None = None, **changes: Any) -> dict[str, Any]:
        written = written or plan()
        payload: dict[str, Any] = build(self.snapshot(written, **changes), written)["payload"]
        return payload
