"""Graphs for a set of files an OS revision imported from a pinned Core commit.

Reads Git objects only. Nothing is checked out or run.
"""

import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

from fzkml_common import ContractError, Record, sha256

from . import CORE_ID, OS_ID, edge, graph, node

_PIN = re.compile(rb"(?m)^commit=(.*)$")
_REPOSITORY = re.compile(rb"(?m)^repository=(.*)$")


def _git_result(repository: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", str(repository), *arguments], capture_output=True, check=False,
    )


def _git(repository: Path, *arguments: str) -> bytes:
    done = _git_result(repository, *arguments)
    if done.returncode:
        raise ContractError("source_unavailable")
    return done.stdout


def _pinned_commit(data: bytes) -> str:
    pins = _PIN.findall(data)
    if len(pins) != 1 or not re.fullmatch(rb"[0-9a-f]{40}", pins[0]):
        raise ContractError("moving_reference")
    repositories = _REPOSITORY.findall(data)
    if repositories and [url.lower() for url in repositories] != [b"https://github.com/fzkml/fzkml"]:
        raise ContractError("pin_repository_mismatch")
    return pins[0].decode("ascii")


def _check_import_inventory(checksums: bytes, files: Mapping[str, bytes]) -> None:
    """Require every copied file and its exact digest exactly once."""
    if not files:
        raise ContractError("source_unavailable")
    expected = [f"{sha256(data)[7:]}  upstream/{path}".encode() for path, data in files.items()]
    if sorted(checksums.splitlines()) != sorted(expected):
        raise ContractError("import_inventory_mismatch")


def pinned(
    core: Path, os_git: Path, os_commit: str, folder: str, candidate: str, *, created_at: str,
) -> tuple[Record, Record, list[str]]:
    """The graph at the pin, the graph if the pin moved to ``candidate``, and the files whose bytes differ.

    ``candidate`` should be on Core's main branch: the pin counts as merged only
    if it is an ancestor of it.
    """
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (os_commit, candidate)):
        raise ContractError("moving_reference")
    manifest = _git(os_git, "show", f"{os_commit}:{folder}/PIN")
    pin = _pinned_commit(manifest)
    prefix = f"{folder}/upstream/"
    names = _git(os_git, "ls-tree", "-r", "-z", "--name-only", os_commit, "--", prefix).decode().split("\0")
    paths = sorted(name.removeprefix(prefix) for name in names if name)
    before = {path: _git(core, "show", f"{pin}:{path}") for path in paths}
    for path, data in before.items():
        if _git(os_git, "show", f"{os_commit}:{prefix}{path}") != data:
            raise ContractError("imported_bytes_differ")
    checksums = _git(os_git, "show", f"{os_commit}:{folder}/SHA256SUMS")
    _check_import_inventory(checksums, before)
    after = {}
    for path in paths:
        listed = _git(core, "ls-tree", "-z", "--name-only", candidate, "--", path)
        if listed:
            after[path] = _git(core, "show", f"{candidate}:{path}")
    merged = _git_result(core, "merge-base", "--is-ancestor", pin, candidate).returncode == 0
    name = f"os:{folder.rsplit('/', 1)[-1]}"
    consumer = node(name, "fixture", "os", repository_id=OS_ID, revision=os_commit, status="UNKNOWN",
                    digest=sha256(checksums))
    pin_node = node(f"os:{folder}/PIN", "configuration", "os", repository_id=OS_ID,
                    revision=os_commit, digest=sha256(manifest))

    def build(files: dict[str, bytes], revision: str, status: str, previous: Record | None) -> Record:
        nodes = [node(f"core:{path}", "fixture", "core", repository_id=CORE_ID, revision=revision,
                      digest=sha256(data), status=status) for path, data in files.items()]
        return graph([consumer, pin_node, *nodes], [edge(name, item["id"]) for item in (pin_node, *nodes)],
                     created_at=created_at, subject=f"git:fzkml-os:{os_commit}:{folder}", previous=previous)

    first = build(before, pin, "MERGED" if merged else "UNKNOWN", None)
    # Nobody has re-pinned: the second graph is a candidate, whatever Core did with the commit.
    second = build(after, candidate, "CANDIDATE", first)
    return first, second, [path for path in paths if after.get(path) != before[path]]
