"""Graphs for a set of files an OS revision imported from a pinned Core commit.

Reads Git objects only. Nothing is checked out or run.
"""

import re
import subprocess
from pathlib import Path

from fzkml_common import ContractError, Record, sha256

from . import CORE_ID, edge, graph, node

_PIN = re.compile(rb"(?m)^commit=(.*)$")


def _git(repository: Path, *arguments: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repository), *arguments], capture_output=True, check=False)
    if done.returncode:
        raise ContractError("source_unavailable")
    return done.stdout


def pinned(
    core: Path, os_git: Path, os_commit: str, folder: str, candidate: str, *, created_at: str,
) -> tuple[Record, Record, list[str]]:
    """The graph at the pin, the graph if the pin moved to ``candidate``, and the files whose bytes differ.

    ``candidate`` should be on Core's main branch: the pin counts as merged only
    if it is an ancestor of it.
    """
    pins = _PIN.findall(_git(os_git, "show", f"{os_commit}:{folder}/PIN"))
    pin = pins[0].decode("ascii", "replace") if len(pins) == 1 else ""
    if not re.fullmatch(r"[0-9a-f]{40}", pin) or not re.fullmatch(r"[0-9a-f]{40}", candidate):
        raise ContractError("moving_reference")
    prefix = f"{folder}/upstream/"
    names = _git(os_git, "ls-tree", "-r", "-z", "--name-only", os_commit, "--", prefix).decode().split("\0")
    paths = sorted(name.removeprefix(prefix) for name in names if name)
    before = {path: _git(core, "show", f"{pin}:{path}") for path in paths}
    for path, data in before.items():
        if _git(os_git, "show", f"{os_commit}:{prefix}{path}") != data:
            raise ContractError("imported_bytes_differ")
    after = {}
    for path in paths:
        listed = _git(core, "ls-tree", "-z", "--name-only", candidate, "--", path)
        if listed:
            after[path] = _git(core, "show", f"{candidate}:{path}")
    merged = subprocess.run(["git", "-C", str(core), "merge-base", "--is-ancestor", pin, candidate],
                            capture_output=True, check=False).returncode == 0
    name = f"os:{folder.rsplit('/', 1)[-1]}"
    # The repository id is left open: Git objects do not contain it.
    consumer = node(name, "fixture", "os", repository_id=None, revision=os_commit, status="UNKNOWN",
                    digest=sha256(_git(os_git, "show", f"{os_commit}:{folder}/SHA256SUMS")))

    def build(files: dict[str, bytes], revision: str, status: str, previous: Record | None) -> Record:
        nodes = [node(f"core:{path}", "fixture", "core", repository_id=CORE_ID, revision=revision,
                      digest=sha256(data), status=status) for path, data in files.items()]
        return graph([consumer, *nodes], [edge(name, item["id"]) for item in nodes],
                     created_at=created_at, subject=f"git:fzkml-os:{os_commit}:{folder}", previous=previous)

    first = build(before, pin, "MERGED" if merged else "UNKNOWN", None)
    # Nobody has re-pinned: the second graph is a candidate, whatever Core did with the commit.
    second = build(after, candidate, "CANDIDATE", first)
    return first, second, [path for path in paths if after.get(path) != before[path]]
