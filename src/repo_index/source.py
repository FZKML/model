"""Verified access to one commit of one repository.

Objects are read with Git plumbing or supplied in memory. Nothing is checked
out, no hook or filter runs and no product code is executed. Every object is
rehashed, so a truncated tree or a substituted blob is rejected.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fzkml_common import ContractError

OID = re.compile(r"[0-9a-f]{40}\Z")
REPO_ID = re.compile(r"[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+\Z")
_MODES = {"100644", "100755", "120000", "160000", "40000"}


@dataclass(frozen=True, order=True)
class Entry:
    path: str
    mode: str
    oid: str

    @property
    def kind(self) -> str:
        return {"120000": "symlink", "160000": "submodule"}.get(self.mode, "blob")


def _path(raw: bytes) -> str:
    try:
        return raw.decode()
    except UnicodeDecodeError:
        raise ContractError("not_utf8", "path") from None


def object_id(kind: str, body: bytes) -> str:
    # SHA-1 is Git's object identity here, not a trust decision of ours.
    return hashlib.sha1(f"{kind} {len(body)}\0".encode() + body, usedforsecurity=False).hexdigest()


def tree_id(entries: list[Entry]) -> str:
    """Recompute the root tree id from a complete recursive listing."""
    root: dict = {}
    for entry in entries:
        parts = entry.path.split("/")
        if any(part in ("", ".", "..") for part in parts) or "\0" in entry.path:
            raise ContractError("invalid_tree", "path")
        if entry.mode not in _MODES or entry.mode == "40000" or not OID.match(entry.oid):
            raise ContractError("invalid_tree", "entry")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                raise ContractError("invalid_tree", "path is file and directory")
        if parts[-1] in node:
            raise ContractError("invalid_tree", "duplicate path")
        node[parts[-1]] = (entry.mode, entry.oid)

    def write(node: dict) -> str:
        rows = []
        for name, value in node.items():
            raw = name.encode()
            if isinstance(value, dict):
                rows.append((raw + b"/", b"40000 " + raw + b"\0" + bytes.fromhex(write(value))))
            else:
                mode, oid = value
                rows.append((raw, mode.encode() + b" " + raw + b"\0" + bytes.fromhex(oid)))
        return object_id("tree", b"".join(row for _, row in sorted(rows)))

    return write(root)


class Source(Protocol):
    repo_id: str
    commit: str
    tree: str
    entries: tuple[Entry, ...]

    def blob(self, oid: str) -> bytes: ...


def _check_repo_id(repo_id: str) -> str:
    if not REPO_ID.match(repo_id):
        raise ContractError("invalid_repository_id")
    return repo_id


class GitSource:
    """One commit read from a local Git object store."""

    def __init__(self, repo_id: str, directory: str | Path, commit: str):
        self.repo_id = _check_repo_id(repo_id)
        if not OID.match(commit):
            # A branch or tag can move between two reads.
            raise ContractError("moving_reference", "a full commit id is required")
        self._directory = str(directory)
        self._blobs: dict[str, bytes] = {}
        self.commit = commit
        body = self._git("cat-file", "commit", commit)
        if object_id("commit", body) != commit:
            raise ContractError("object_mismatch", "commit")
        self.tree = body.split(b"\n", 1)[0].removeprefix(b"tree ").decode()
        listing = self._git("ls-tree", "-r", "-z", "--full-tree", commit)
        entries = []
        for row in listing.split(b"\0"):
            if row:
                meta, path = row.split(b"\t", 1)
                mode, _, oid = meta.decode().split(" ")
                entries.append(Entry(_path(path), mode, oid))
        self.entries = tuple(sorted(entries))
        if tree_id(list(self.entries)) != self.tree:
            raise ContractError("truncated_tree")

    def _command(self, *args: str) -> list[str]:
        return ["git", "-C", self._directory, *args]

    @staticmethod
    def _environment() -> dict[str, str]:
        return {
            "PATH": os.environ.get("PATH", ""),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }

    def _git(self, *args: str) -> bytes:
        done = subprocess.run(
            self._command(*args), capture_output=True, env=self._environment(), check=False
        )
        if done.returncode:
            raise ContractError("missing_object", args[0])
        return done.stdout

    def first_parents(self, limit: int) -> list[str]:
        """This commit and its first parents, newest first. A shallow clone just ends earlier."""
        if limit < 1:
            raise ContractError("invalid_limit")
        out = self._git("rev-list", "--first-parent", f"--max-count={limit}", self.commit)
        return out.decode().split()

    def blob(self, oid: str) -> bytes:
        if not self._blobs:  # one read of every tracked blob, then served from memory
            self._read_blobs()
        body = self._blobs.get(oid)
        if body is None:
            raise ContractError("missing_object", "blob")
        if object_id("blob", body) != oid:
            raise ContractError("object_mismatch", "blob")
        return body

    def _read_blobs(self) -> None:
        wanted = sorted({e.oid for e in self.entries if e.kind == "blob"})
        done = subprocess.run(
            self._command("cat-file", "--batch"),
            input="".join(oid + "\n" for oid in wanted).encode(),
            capture_output=True,
            env=self._environment(),
            check=False,
        )
        data, at = done.stdout, 0
        for oid in wanted:
            end = data.find(b"\n", at)
            head = data[at:end].split(b" ")
            if done.returncode or end < 0 or len(head) != 3 or head[1] != b"blob":
                raise ContractError("missing_object", "blob")
            at = end + 1 + int(head[2])
            self._blobs[oid] = data[end + 1 : at]
            at += 1


class MemorySource:
    """Synthetic repository. Its commit id is a real hash over a fixed header."""

    def __init__(self, repo_id: str, files: dict[str, str | bytes], message: str = "synthetic"):
        self.repo_id = _check_repo_id(repo_id)
        self._blobs: dict[str, bytes] = {}
        entries = []
        for path, value in files.items():
            body = value.encode() if isinstance(value, str) else value
            oid = object_id("blob", body)
            self._blobs[oid] = body
            entries.append(Entry(path, "100644", oid))
        self.entries = tuple(sorted(entries))
        self.tree = tree_id(list(self.entries))
        self.commit = object_id("commit", f"tree {self.tree}\n\n{message}\n".encode())

    def blob(self, oid: str) -> bytes:
        try:
            return self._blobs[oid]
        except KeyError:
            raise ContractError("missing_object", "blob") from None


class ListingSource:
    """A provider's recursive listing (for example a hosted tree API response)."""

    def __init__(
        self,
        repo_id: str,
        commit: str,
        tree: str,
        entries: list[Entry],
        blobs: dict[str, bytes],
        truncated: bool = False,
    ):
        self.repo_id = _check_repo_id(repo_id)
        if truncated or tree_id(entries) != tree:
            raise ContractError("truncated_tree")
        self.commit, self.tree, self.entries = commit, tree, tuple(sorted(entries))
        self._blobs = blobs

    def blob(self, oid: str) -> bytes:
        body = self._blobs.get(oid)
        if body is None or object_id("blob", body) != oid:
            raise ContractError("object_mismatch", "blob")
        return body
