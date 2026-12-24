"""Synthetic control checks and matrices (#35)."""

from typing import Any

from fzkml_common import Record
from os_assurance.isolation import CONTROLS, matrix, observation
from support import NOW, digest, encode

from .machine import KERNEL, MEASURED, emulator, physical, seal, tampered

PROFILE = digest("6")
WHERE = {"emulator": "qemu:q35:tcg", "physical": "ref-synthetic-01"}
RUNS = {"emulator": seal(emulator()), "physical": seal(physical())}


def observe(control: str, where: str = "emulator", **changes: Any) -> Record:
    spec = CONTROLS[control]
    return observation(**{
        "control": control, "result": "HELD", "environment": where, "kernel": KERNEL,
        "machine": WHERE[where], "device_profile": PROFILE if spec["device"] else None,
        "evidence": RUNS[where]["envelope"]["digest"], "created_at": NOW,
        "stimulus": spec.get("stimulus", "none"), **changes})


def table(where: str = "emulator", **changes: Any) -> Record:
    return matrix(**{
        "kernel": KERNEL, "machine": WHERE[where], "environment": where,
        "device_profile": PROFILE, "created_at": NOW, "boards": MEASURED, "runs": [RUNS[where]], **changes})


def build() -> dict[str, bytes]:
    held = observe("wx_exclusive")
    violated = observe("ipc_rights_checked", result="VIOLATED")
    return {
        "valid/control-held.json": encode(held),
        "valid/control-violated.json": encode(violated),
        "valid/matrix-boot-only.json": encode(table()),
        "valid/matrix-mixed.json": encode(table(observations=[held, violated], not_run=["quota_enforced"])),
        "valid/matrix-physical-boot-only.json": encode(table("physical")),
        "invalid/schema_violation--boot-as-control-result.json": encode(tampered(held, result="BOOTED")),
        "invalid/schema_violation--host-matrix.json": encode(tampered(table(), environment="host")),
    }
