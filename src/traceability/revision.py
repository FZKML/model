"""What two OS artifacts stand on at two OS commits, and what changed between them. Reads Git objects only.

  PYTHONPATH=src python3 -m traceability.revision CORE_GIT OS_GIT CORE_MAIN OS_MAIN OLD_OS_COMMIT NEW_OS_COMMIT
"""

import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, sha256

from . import CORE_ID, OS_ID, edge, graph, impact, node, outdated, trace
from .pin import _check_import_inventory, _git, _pinned_commit

NOW = "1970-01-01T00:00:00Z"  # fixed, so the digests can be replayed
KERNEL, VECTORS = "os:kernel-source", "os:pilot-a1"
_FOLDER = "fixtures/pilot-a1"
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")

# Which files decide a build or define a check. Written by hand from the OS repository: see README.md.
KERNEL_TARGET = "x86_64-unknown-none"
KERNEL_CONFIGURATION = (".cargo/config.toml", "Cargo.toml", "kernel/Cargo.toml", "kernel/build.rs", "kernel/linker.ld")
KERNEL_SCOPE = ("docs/hardware/test-matrix.json", "tools/ci/os-kernel.sh", "tools/ci/os-qemu.sh", "tools/qemu/pins.json")
VECTOR_CONFIGURATION = (f"{_FOLDER}/PIN",)
VECTOR_SCOPE = ("tools/ci/baseline-negative.sh", "tools/ci/fixtures-negative.sh", "tools/ci/os-fixtures.sh",
                "tools/fixtures/compare_baseline.py", "tools/fixtures/hosted-baseline.sh", "tools/fixtures/pilot_a1.py")


class _Side:
    """Nodes of one repository at one commit."""

    def __init__(self, git: Path, side: str, repository_id: int, commit: str, main: str) -> None:
        if not _COMMIT.match(commit) or not _COMMIT.match(main):
            raise ContractError("moving_reference")
        merged = subprocess.run(["git", "-C", str(git), "merge-base", "--is-ancestor", commit, main],
                                capture_output=True, check=False).returncode
        if merged not in (0, 1):
            raise ContractError("source_unavailable")
        self.git, self.side, self.repository_id, self.commit = git, side, repository_id, commit
        # Not on main: it may be anything, so it is not called a candidate either.
        self.status = "UNKNOWN" if merged else "MERGED"

    def read(self, path: str) -> bytes:
        return _git(self.git, "show", f"{self.commit}:{path}")

    def node(self, name: str, kind: str, content: bytes, **options: Any) -> dict[str, Any]:
        return node(f"{self.side}:{name}", kind, self.side, repository_id=self.repository_id, revision=self.commit,
                    digest=sha256(content), status=self.status, **options)

    def file(self, path: str, kind: str) -> dict[str, Any]:
        return self.node(path, kind, self.read(path))

    def tree(self, folders: Iterable[str]) -> bytes:
        """Mode, blob and path of every file, which fixes every byte below these folders."""
        found = _git(self.git, "ls-tree", "-r", "-z", self.commit, "--", *(f"{item}/" for item in folders))
        if not found:
            raise ContractError("source_unavailable")
        return found


def _table(data: bytes) -> dict[str, Any]:
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ContractError("malformed_source") from None


def _local_crates(side: _Side, folder: str) -> set[str]:
    """The folder and every crate it reaches through ``path``, whatever the target or feature."""
    found, queue = {folder}, [folder]
    while queue:
        here = queue.pop()
        manifest = _table(side.read(f"{here}/Cargo.toml"))
        for table in [manifest, *manifest.get("target", {}).values()]:
            for kind in ("dependencies", "build-dependencies"):
                for item in table.get(kind, {}).values():
                    if not isinstance(item, Mapping):
                        continue
                    if item.get("workspace"):
                        raise ContractError("unsupported_dependency")  # Its path would be in another file.
                    if "path" in item:
                        path = _inside(here, item["path"])
                        if path not in found:
                            found.add(path)
                            queue.append(path)
    return found


def _inside(folder: str, relative: str) -> str:
    parts = folder.split("/")
    for part in relative.split("/"):
        if part == "..":
            if not parts:
                raise ContractError("unsupported_dependency")
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def snapshot(core_git: Path, os_git: Path, *, core_main: str, os_main: str, os_commit: str) -> Record:
    """The dependency graph of the kernel source and of the imported Core vectors at one OS commit."""
    system = _Side(os_git, "os", OS_ID, os_commit, os_main)
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    def artifact(item: dict[str, Any], inputs: Iterable[dict[str, Any]]) -> None:
        nodes[item["id"]] = item
        for below in inputs:
            nodes[below["id"]] = below
            edges.append(edge(item["id"], below["id"], below["features"]))

    if KERNEL_TARGET not in _table(system.read("rust-toolchain.toml")).get("toolchain", {}).get("targets", []):
        raise ContractError("unknown_target")
    artifact(system.node("kernel-source", "crate", system.tree(sorted(_local_crates(system, "kernel")))), [
        system.file("Cargo.lock", "feature_lock"), system.file("rust-toolchain.toml", "toolchain"),
        # A built-in target. Only its name is here: the toolchain defines the rest and is an input itself.
        system.node(f"target/{KERNEL_TARGET}", "build_target", KERNEL_TARGET.encode()),
        *(system.file(path, "configuration") for path in KERNEL_CONFIGURATION),
        *(system.file(path, "verification_scope") for path in KERNEL_SCOPE),
    ])

    pin = _pinned_commit(system.read(f"{_FOLDER}/PIN"))
    upstream = _Side(core_git, "core", CORE_ID, pin, core_main)
    prefix = f"{_FOLDER}/upstream/"
    names = _git(os_git, "ls-tree", "-r", "-z", "--name-only", os_commit, "--", prefix).decode().split("\0")
    imported, files = [], {}
    for path in sorted(name.removeprefix(prefix) for name in names if name):
        data = upstream.read(path)
        item = upstream.node(path, "fixture" if path.startswith("specs/vectors/") else "spec", data)
        if system.read(prefix + path) != data:
            raise ContractError("imported_bytes_differ")
        imported.append(item)
        files[path] = data
    checksums = system.read(f"{_FOLDER}/SHA256SUMS")
    _check_import_inventory(checksums, files)
    artifact(system.node("pilot-a1", "fixture", checksums), [
        *imported,
        # The hosted check runs in a Core checkout, so Core's lock and toolchain decide it, not the OS's.
        upstream.file("Cargo.lock", "feature_lock"), upstream.file("rust-toolchain.toml", "toolchain"),
        *(system.file(path, "configuration") for path in VECTOR_CONFIGURATION),
        *(system.file(path, "verification_scope") for path in VECTOR_SCOPE),
    ])
    return graph(nodes.values(), edges, created_at=NOW, subject=f"git:fzkml-os:{os_commit}")


def main(arguments: list[str]) -> int:
    if len(arguments) != 6:
        print(__doc__)
        return 2
    core_git, os_git = Path(arguments[0]), Path(arguments[1])
    options = {"core_main": arguments[2], "os_main": arguments[3]}
    before = snapshot(core_git, os_git, os_commit=arguments[4], **options)
    after = snapshot(core_git, os_git, os_commit=arguments[5], **options)
    for name in (KERNEL, VECTORS):
        first = trace(before, name, created_at=NOW)
        payload = first["payload"]
        print(f"{name}: {payload['standing']}, {len(payload['inputs']) - 1} inputs, trace {first['envelope']['digest']}")
        print("  Core revisions:", *(payload["core_revisions"] or ["none"]))
        print("  missing:", *(payload["missing"] or ["nothing"]))
        old = {item["id"]: item["digest"] for item in payload["inputs"]}
        new = {item["id"]: item["digest"] for item in trace(after, name, created_at=NOW)["payload"]["inputs"]}
        print("  outdated:", *(outdated(first, after) or ["no"]))
        print("  other bytes:", *(sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key)) or ["none"]))
    print("impact", impact(before, after, created_at=NOW)["envelope"]["digest"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
