"""Record what a pinned Core commit fixes about its environment, and what it leaves open.

python -m reproduction --git DIR --commit OID

Reads Git objects only. Nothing is built, installed or run.
"""

import argparse
import json
import re
import subprocess
import tomllib

from fzkml_common import ContractError, canonical, payload_digest, sha256

from . import missing

REPOSITORY = "github.com/fzkml/fzkml"


def _git(directory: str, *arguments: str) -> bytes:
    done = subprocess.run(
        ["git", "--no-replace-objects", "-C", directory, *arguments],
        capture_output=True, check=False, timeout=60,
    )
    if done.returncode:
        raise ContractError("source_unavailable")
    return done.stdout


def manifest(directory: str, commit: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ContractError("invalid_commit")
    paths = ("Cargo.lock", "uv.lock", "rust-toolchain.toml", "pyproject.toml")
    files = {path: _git(directory, "cat-file", "blob", f"{commit}:{path}") for path in paths}
    parsed = {path: tomllib.loads(data.decode()) for path, data in files.items()}
    dependencies = []
    for lock in ("Cargo.lock", "uv.lock"):
        for item in parsed[lock]["package"]:
            if lock == "uv.lock":
                if "registry" not in item["source"]:
                    continue
                # A package has several files. Which one is installed depends on the platform.
                digest = sha256(canonical(item))
            elif "checksum" in item:
                digest = "sha256:" + item["checksum"]
            else:
                continue  # A crate of the repository itself is part of the source.
            dependencies.append(
                {"repository": REPOSITORY, "name": f"{lock}:{item['name']}",
                 "locked": {"version": item["version"], "digest": digest}, "observed": None}
            )
    python = parsed["pyproject.toml"]["project"]["requires-python"]
    return {
        "schema_version": "1.0.0",
        "repositories": [{
            "repository": REPOSITORY, "commit": commit,
            "tree": _git(directory, "rev-parse", f"{commit}^{{tree}}").decode().strip(), "clean": True,
            "toolchains": [
                {"id": "python", "version": python.removeprefix("=="), "digest": None},
                {"id": "rust", "version": parsed["rust-toolchain.toml"]["toolchain"]["channel"], "digest": None},
            ],
            "locks": [{"path": path, "digest": sha256(files[path])} for path in ("Cargo.lock", "uv.lock")],
        }],
        "dependencies": dependencies,
        "flags": None, "target": None, "runtime": None, "image": None, "hardware": None,
        "randomness": None, "inputs": None, "command": None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--git", required=True)
    parser.add_argument("--commit", required=True)
    arguments = parser.parse_args()
    found = manifest(arguments.git, arguments.commit)
    summary = {
        "manifest": payload_digest(found),
        "repositories": found["repositories"],
        "locked_dependencies": len(found["dependencies"]),
        "missing": missing(found),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
