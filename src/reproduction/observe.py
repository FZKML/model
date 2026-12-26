"""Describe the machine that runs this, and leave ``null`` where it cannot be known from inside."""

from __future__ import annotations

import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, sha256


def _git(root: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "--no-replace-objects", "-C", str(root), *arguments], capture_output=True, check=False, timeout=60
    )
    if done.returncode:
        raise ContractError("source_unavailable")
    return done.stdout.decode().strip()


def name(text: str) -> str:
    """Only the characters that a record allows in a name."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")[:200] or "unknown"


def _library() -> dict[str, str] | None:
    """The C library that this process loaded, by its bytes."""
    try:
        maps = Path("/proc/self/maps").read_text()
    except OSError:
        return None
    found = re.search(r"(/\S*/(?:libc[.-]|ld-musl)\S*)", maps)
    version = "-".join(part for part in platform.libc_ver() if part)
    if not found or not version:
        return None
    try:
        return {"version": name(version), "digest": sha256(Path(found[1]).read_bytes())}
    except OSError:
        return None


def _processor() -> str:
    try:
        found = re.search(r"^model name\s*:\s*(.+)$", Path("/proc/cpuinfo").read_text(), re.M)
    except OSError:
        found = None
    return name(found[1] if found else platform.machine())


def observe(
    root: Path, repository: str, *, command: list[str], inputs: list[dict[str, Any]],
    randomness: list[dict[str, Any]], image: dict[str, str] | None = None,
) -> dict[str, Any]:
    """A manifest for a command that needs the interpreter and nothing installed beside it.

    ``image`` has to come from whoever started the container. Nothing inside can prove it.
    """
    interpreter = Path(sys.executable).resolve()
    return {
        "schema_version": "1.0.0",
        "repositories": [{
            "repository": repository, "commit": _git(root, "rev-parse", "HEAD"),
            "tree": _git(root, "rev-parse", "HEAD^{tree}"),
            "clean": not _git(root, "status", "--porcelain"),
            "toolchains": [{
                "id": name(platform.python_implementation().lower()), "version": platform.python_version(),
                "digest": sha256(interpreter.read_bytes()),
            }],
            "locks": [{"path": "requirements.txt", "digest": sha256((root / "requirements.txt").read_bytes())}],
        }],
        "dependencies": [],
        "flags": [],
        "target": {"triple": name(f"{platform.machine()}-{sys.platform}"), "cpu": _processor(), "features": []},
        "runtime": _library(),
        "image": image,
        "hardware": {"class": name(platform.machine()), "accelerator": None},
        "randomness": randomness, "inputs": inputs, "command": command,
    }
