"""Read what the products' CI already writes, and name what each file leaves out.

Shared by the Core and OS readers. The input is a file somebody already has: nothing is downloaded.
It is untrusted output of a build. Only the fields named here are kept, and no text of a failure.
"""

import json
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, payload_digest, seal, sha256

from .projection import refuse_secrets

MAX_BYTES = 1 << 20
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
_NUMBER = re.compile(r"[1-9][0-9]{0,17}\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")

# What a reader needs to say which exact run, tools and inputs a result belongs to.
WANTED = ("repository", "run_id", "attempt", "job", "tested_commit", "head_commit", "workflow_blob", "clean_tree",
          "toolchain", "runner_image", "scope", "reproduction")

Fields = dict[str, Any]


def pick(value: Any, pattern: re.Pattern[str]) -> str | None:
    """The value if it has this form. Placeholders such as "local" and "unknown" are not values."""
    return value if isinstance(value, str) and pattern.match(value) else None


def commit(value: Any) -> str | None:
    return pick(value, _COMMIT)


def number(value: Any) -> int | None:
    text = pick(value, _NUMBER)
    return int(text) if text else None


def file(role: str, digest: Any, size: Any = None) -> dict[str, Any]:
    if not isinstance(digest, str) or not _HEX.match(digest):
        raise ContractError("malformed_output")
    return {"role": role, "digest": f"sha256:{digest}", "bytes": size}


def assertion(id: str, outcome: str) -> dict[str, str]:
    return {"id": id, "outcome": outcome}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(pairs)) != len(pairs):
        raise ContractError("duplicate_key")
    return dict(pairs)


def _constant(_: str) -> Any:
    raise ContractError("malformed_output")


def _parse(data: bytes) -> Any:
    # The products write floats, such as seconds, which the record contract refuses. None is kept.
    if len(data) > MAX_BYTES:
        raise ContractError("too_large")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant)
    except ContractError:
        raise
    except (RecursionError, ValueError):
        raise ContractError("malformed_output") from None


def read(
    formats: Mapping[str, Callable[[Any], Fields]], format: str, data: bytes, *, created_at: str,
    run: Mapping[str, Any] | None = None, job: str | None = None,
) -> Record:
    """Normalize one file. ``run`` is GitHub's metadata of the attempt it is said to come from."""
    if format not in formats:
        raise ContractError("unknown_format")
    if job is not None and run is None:
        raise ContractError("malformed_output")
    try:
        body = _parse(data)
        found = {"assertions": [], "files": [], "states": [], **formats[format](body)}
        ids = [item["id"] for item in found["assertions"]]
        if len(set(ids)) != len(ids):
            same = len({(item["id"], item["outcome"]) for item in found["assertions"]}) == len(set(ids))
            raise ContractError("duplicate_result" if same else "conflicting_result")
        bound = _bound(found, run, job) if run is not None else "UNCHECKED"
    except (AttributeError, KeyError, TypeError):
        raise ContractError("malformed_output") from None
    payload = {
        "schema_version": "1.0.0", "format": format, "content": sha256(data), "binding": bound,
        **{key: found.get(key) for key in WANTED},
        "assertions": sorted(found["assertions"], key=lambda item: str(item["id"])),
        "files": sorted(found["files"], key=lambda item: (item["role"], item["digest"])),
        "states": sorted(set(found["states"])),
        "missing": sorted([key for key in WANTED if found.get(key) is None]
                          + ([] if found["assertions"] else ["assertions"]) + ([] if found["files"] else ["files"])),
    }
    refuse_secrets(payload)
    return seal(
        kind="ci_event.output", subject_id=f"output:{format}:{payload['content']}", payload=payload, purpose="evidence",
        actor={"id": "tool:ci-adapter", "role": "producer"}, policy_epoch=0, created_at=created_at,
        outcome="NO_DECISION", reasons=["producer_output_only"], invalidated_by=["format_changed", "source_commit_changed"],
    )


def _bound(found: Fields, run: Mapping[str, Any], job: str | None) -> str:
    """EXACT, PARTIAL or a refusal. What the file does not say is never filled in from the run."""
    said = [(found.get("run_id"), run["id"]), (found.get("attempt"), run["run_attempt"])]
    if run["event"] in ("push", "schedule", "workflow_dispatch"):
        said.append((found.get("tested_commit"), run["head_sha"]))
    else:
        # A pull request run tests a merge commit, so only a stated head can be compared.
        said.append((found.get("head_commit"), run["head_sha"]))
    repository = run.get("repository")
    if repository is not None:
        produced = found.get("repository")
        said.append((produced.lower() if produced is not None else None, repository["full_name"].lower()))
    if job is not None:
        said.append((found.get("job"), job))
    if any(ours is not None and ours != theirs for ours, theirs in said):
        raise ContractError("wrong_run")
    return "EXACT" if all(ours is not None for ours, _ in said) else "PARTIAL"


def changed(sources: Iterable[Mapping[str, str]], checkout: str | Path, revision: str = "HEAD") -> list[str]:
    """Product files that define a format and no longer have the bytes this reader was written from."""
    found = set()
    for item in sources:
        done = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--verify", "-q", f"{revision}:{item['path']}"],
                              capture_output=True, text=True, check=False)
        if done.stdout.strip() != item["blob"]:
            found.add(item["path"])
    return sorted(found)


def uncovered(contracts: Iterable[Mapping[str, Any]], checkout: str | Path, revision: str = "HEAD") -> list[str]:
    """Workflow files that no contract describes, so their runs cannot be judged."""
    known = {item["path"] for contract in contracts for item in (contract["workflow"], *contract["called"])}
    done = subprocess.run(["git", "-C", str(checkout), "ls-tree", "-z", "--name-only", revision, ".github/workflows/"],
                          capture_output=True, text=True, check=False)
    if done.returncode:
        raise ContractError("source_unavailable")
    return sorted({name for name in done.stdout.split("\0") if name} - known)


# Core's own formats.

_RUN_STATES = {"completed": "PASS", "failed": "FAIL", "timed-out": "FAIL", "unavailable": "UNAVAILABLE"}


def _state(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9:-]{0,99}", value):
        raise ContractError("malformed_output")
    return re.sub(r"[^a-z0-9]+", "_", value)[:63].strip("_")


def _journal(body: Any) -> Fields:
    """``ci-run-1.0.0``, uploaded as ``journal-*``."""
    if body["version"] != 1:
        raise ContractError("unknown_format")
    return {
        "repository": None, "run_id": number(body["workflow_run"]), "attempt": number(body["attempt"]),
        "tested_commit": commit(body["source_sha"]), "scope": f"profile:{body['profile']}",
        "states": [f"computation_{_state(body['status'])}"],
        # A repetition that did not end is not a pass and not a failure.
        "assertions": [assertion(f"{body['profile']}:repetition-{item['index']}", _RUN_STATES.get(item["status"], "SKIP"))
                       for item in body["repetitions"]],
    }


def _outcome(body: Any) -> Fields:
    """``research-outcome.json``, uploaded as ``outcome-*``. Its repetitions have no index of their own."""
    if body["version"] != 1:
        raise ContractError("unknown_format")
    return {
        "run_id": number(body["workflow_run"]), "attempt": number(body["attempt"]),
        "tested_commit": commit(body["source_sha"]),
        "scope": None if body["profile"] is None else f"profile:{body['profile']}",
        "states": [f"computation_{_state(body['computation']['status'])}", f"journal_{_state(body['journal'])}",
                   f"publication_{_state(body['publication'])}"],
    }


def _gates(body: Any) -> Fields:
    """The evidence gates of ``scripts/ci-evidence``. Written in the required ``validate`` job, never uploaded."""
    if body["schema_version"] != "1.0.0":
        raise ContractError("unknown_format")
    about = body["provenance"]
    return {
        "run_id": number(about["workflow_run"]), "attempt": number(about["workflow_attempt"]),
        "tested_commit": commit(body["source_commit"]), "clean_tree": not _flag(body["source_dirty"]),
        "scope": f"fixture:{body['fixture_id']}",
        "assertions": [assertion(f"gate:{item['issue']}:{item['id']}", "PASS" if item["expected"] == item["observed"] else "FAIL")
                       for item in body["gates"]],
        "files": [file("fixture", body["fixture_sha256"]), file("native-binary", about["native_binary_sha256"]),
                  file("cargo-lock", about["cargo_lock_sha256"]),
                  *(file(f"source:{name}", digest) for name, digest in body["source_files"].items())],
    }


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ContractError("malformed_output")
    return value


FORMATS: dict[str, Callable[[Any], Fields]] = {
    "fzkml/ci-run-1.0.0": _journal, "fzkml/evidence-gates-1.0.0": _gates, "fzkml/research-outcome-1": _outcome,
}
REVISION = "43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37"
SOURCES = (
    {"path": "schemas/ci-run-1.0.0.json", "blob": "c2e6d75d92b0addfdb2b9c3cf41e46b949c05ae6"},
    {"path": "specs/ci/evidence-run-v1.schema.json", "blob": "254bca65c5754fee0ea90f83a2869e2999d6de4b"},
    {"path": "src/fzkml_ci/evidence_gates.py", "blob": "198d62f969bf2a2d4e8396a35f3bf2d8d4013d01"},
    {"path": "src/fzkml_ci/research.py", "blob": "1047ed1ae9ed5630cd75c96d8c5989273c66bcd3"},
)


def read_output(format: str, data: bytes, **options: Any) -> Record:
    return read(FORMATS, format, data, **options)
