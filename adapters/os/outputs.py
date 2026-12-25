"""Read what FZKML/fzkml-os CI already writes. See ../core/SIGNALS.md."""

import re
from collections.abc import Callable
from typing import Any

from adapters.core.outputs import Fields, assertion, commit, file, number, pick, read
from fzkml_common import ContractError, Record, payload_digest

_IMAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


def _image(*parts: Any) -> str | None:
    """``ImageOS`` and ``ImageVersion``. One without the other does not name an image."""
    return "-".join(parts) if len(parts) == 2 and all(pick(item, _IMAGE) for item in parts) else None


def _evidence(body: Any) -> Fields:
    """``schemas/evidence-v1.json``: one boot under QEMU or on a machine."""
    if body["schema_version"] not in ("1.0.0", "1.1.0"):
        raise ContractError("unknown_format")
    if body["payload"] not in ("kernel", "test-stub") or body["record_kind"] not in ("emulator", "physical"):
        raise ContractError("malformed_output")
    name, outcome = body["name"], body["outcome"]
    failed = [item for item in body["tests"] if item["outcome"] != "pass"]
    if outcome == "pass" and (failed or body["panic"]["detected"] or body["exit"]["timed_out"]):
        raise ContractError("contradictory_output")
    kind = "kernel" if body["payload"] == "kernel" else "stub"  # A stub's result is never a kernel's.
    command = body.get("command")
    if command is not None and not (isinstance(command, list) and all(isinstance(item, str) for item in command)):
        raise ContractError("malformed_output")
    return {
        "tested_commit": commit(body["source_revision"]), "clean_tree": body["source_tree_clean"],
        "runner_image": _image(*str(body["environment"]["runner_image"]).split(" ")),
        "scope": f"{body['record_kind']}:{kind}:{name}",
        # The arguments hold paths of the machine that ran it, so only their digest is kept.
        "reproduction": payload_digest({"command": command}) if command else None,
        "states": [f"outcome_{outcome}", f"payload_{body['payload'].replace('-', '_')}",
                   "firmware_pinned" if body["firmware"]["pinned"] is True else "firmware_not_pinned"],
        # A boot that must be rejected passes by ending as expected.
        "assertions": [assertion(f"boot:{kind}:{name}", "PASS" if outcome == body["expected_outcome"] else "FAIL"),
                       *(assertion(f"test:{kind}:{name}:{item['name']}", {"pass": "PASS", "fail": "FAIL"}[item["outcome"]])
                         for item in body["tests"])],
        "files": [*(file(item["role"], item["sha256"], item["bytes"]) for item in body["artifacts"]),
                  *(file(f"firmware:{body['firmware']['name']}:{item['role']}", item["sha256"]) for item in body["firmware"]["files"]),
                  file("serial-log", body["serial"]["sha256"], body["serial"]["bytes"])],
    }


def _diagnostics(body: Any) -> Fields:
    """``manifest.json`` of ``tools/ci/ci-diag.sh``: who ran, before anything did."""
    if body["record_kind"] != "ci-diagnostics":
        raise ContractError("unknown_format")
    return {
        "repository": pick(body["repository"], _REPOSITORY), "run_id": number(body["run_id"]),
        "attempt": number(body["run_attempt"]), "job": pick(body["job"], _IMAGE), "tested_commit": commit(body["sha"]),
        "runner_image": _image(body["image_os"], body["image_version"]), "scope": f"lane:{body['lane']}",
    }


def _matrix(body: Any) -> Fields:
    """``result.json`` of the test-matrix lane. A green lane can hold no evidence at all."""
    result = body["result"]
    if body["lane"] != "test-matrix" or result not in ("ok", "zero-evidence", "absent-artifact", "invalid", "stale"):
        raise ContractError("unknown_format")
    if (result == "ok") != (result in ("ok", "zero-evidence") and body["filled_cells"] > 0):
        raise ContractError("contradictory_output")
    return {"scope": "lane:test-matrix", "states": [f"result_{result.replace('-', '_')}"],
            "assertions": [assertion("lane:test-matrix", {"ok": "PASS", "zero-evidence": "SKIP"}.get(result, "FAIL"))]}


FORMATS: dict[str, Callable[[Any], Fields]] = {
    "fzkml-os/ci-diagnostics": _diagnostics, "fzkml-os/evidence-1": _evidence, "fzkml-os/test-matrix-result": _matrix,
}
REVISION = "d08dab5e2708404483e1245f33223eed7237a7ba"
SOURCES = (
    {"path": "schemas/evidence-v1.json", "blob": "e6f8ce01a515ccd508e55183bd96d47f55845c6a"},
    {"path": "tools/ci/ci-diag.sh", "blob": "d17f7106b233c7725605dcb67489a3921c2f684f"},
    {"path": "tools/ci/test-matrix.sh", "blob": "d55f1efdf81feb58a946e7ec56bc4456c1b864d9"},
    {"path": "tools/matrix/test_matrix.py", "blob": "b884409b5512d37cab8c924f62d1271425a58ddc"},
)


def read_output(format: str, data: bytes, **options: Any) -> Record:
    return read(FORMATS, format, data, **options)
