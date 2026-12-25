"""Milestones read from the serial log itself, not from what someone says it contains.

The patterns follow ``tools/ci/milestones.py`` in fzkml-os. No line of the log is kept.
"""

import re
from collections.abc import Mapping
from typing import Any

from fzkml_common import ContractError, sha256

from . import from_os_record

_ESCAPE = re.compile(r"\x1b\[[0-9;=?]*[A-Za-z]")
_LIMIT = 8 << 20
_HANDOFF = {"ovmf": r"BdsDxe: starting Boot", "seabios": r"^fzkml-boot-bios stage 2$"}
_LOADER = {"ovmf": r"^fzkml-boot-uefi \d+\.\d+\.\d+$", "seabios": r"^fzkml-boot-bios \d+\.\d+\.\d+$"}
_DIGEST = re.compile(r"^kernel-sha256 ([0-9a-f]{64})$")
_SUMMARY = re.compile(r"^ktest: (\d{1,9}) passed, (\d{1,9}) failed$")
_LATER = {
    "kernel_digest": _DIGEST.pattern, "entering_kernel": r"^loader: .*; entering kernel$",
    "kernel_banner": r"^FZKML kernel \d+\.\d+\.\d+ ", "nx_enabled": r"^cpu: nx on ",
    "frame_allocator": r"^frames: span ", "kernel_page_tables": r"^vm: kernel tables at ",
    "guarded_stack": r"^vm: running on guarded stack ", "interrupt_controller": r"^apic: ",
    "test_summary": _SUMMARY.pattern,
}
# One boot prints each of these once. A second one means the machine went round again.
_ONCE = ("firmware_handoff", "loader_banner", "kernel_banner")
_PANIC = re.compile(r"fzkml-panic:")
_TEST = re.compile(r"fzkml-test: [a-z0-9][a-z0-9._-]* (pass|fail)\b")
# The OS names the path of a board, not a firmware project.
_BOARD = {"uefi": "ovmf", "legacy-bios": "seabios"}


def read_serial(log: bytes, family: str) -> dict[str, Any]:
    """The first pass of a boot: milestones as printed, the loader's digest, the test results."""
    family = _BOARD.get(family, family)
    if family not in _HANDOFF:
        raise ContractError("unknown_firmware_path")
    if len(log) > _LIMIT:
        raise ContractError("too_large")
    patterns = {name: re.compile(text) for name, text in (
        ("firmware_handoff", _HANDOFF[family]), ("loader_banner", _LOADER[family]), *_LATER.items())}
    reached: list[str] = []
    digest, summary, restarted, panic = None, None, False, False
    tests = {"passed": 0, "failed": 0}
    for raw in log.decode("utf-8", "replace").split("\n"):
        line = _ESCAPE.sub("", raw).replace("\r", "").rstrip()
        panic = panic or bool(_PANIC.search(line))
        for result in _TEST.findall(line):
            tests["passed" if result == "pass" else "failed"] += 1
        for name, pattern in patterns.items():
            found = pattern.search(line)
            if not found or restarted:
                continue
            if name in reached:
                restarted = name in _ONCE
                continue
            reached.append(name)
            if name == "kernel_digest":
                digest = f"sha256:{found[1]}"
            if name == "test_summary":
                summary = {"passed": int(found[1]), "failed": int(found[2])}
    return {"milestones": reached, "loader": digest, "tests": tests, "summary": summary,
            "restarted": restarted, "panic": panic}


def from_os_run(
    source: Mapping[str, Any], log: bytes, *, kernel_built: str | None, image_manifest: str, target: str,
) -> dict[str, Any]:
    """``from_os_record``, with everything the log can show taken from the log.

    The log has to be the one the record names, and must not contradict it.
    """
    try:
        named = source["serial"]
        if sha256(log) != f"sha256:{named['sha256']}" or len(log) != named["bytes"]:
            raise ContractError("serial_mismatch")
        seen = read_serial(log, str(source["firmware"]["name"]).lower())
        detected = source["panic"]["detected"]
    except (KeyError, TypeError, AttributeError):
        raise ContractError("malformed_metadata") from None
    body = from_os_record(source, kernel_built=kernel_built, milestones=seen["milestones"],
                          image_manifest=image_manifest, target=target)
    if seen["panic"] != detected or seen["tests"] != body["tests"] \
            or seen["summary"] not in (None, seen["tests"]):
        raise ContractError("serial_contradicts_record")
    if body["kernel"] is not None:
        body["kernel"]["loader"] = seen["loader"]
    if seen["restarted"]:
        body["termination"] = "reset"
    return body
