"""Synthetic control checks and matrices (#35)."""

from typing import Any

from fzkml_common import Record, sha256
from os_assurance.isolation import CONTROLS, from_serial, matrix, observation, specification
from os_assurance.isolation.specification import cases_of
from support import NOW, digest, encode, reseal

from .machine import KERNEL, MEASURED, emulator, physical, seal, tampered

PROFILE = digest("6")
WHERE = {"emulator": "qemu:q35:tcg", "physical": "ref-synthetic-01"}
RUNS = {"emulator": seal(emulator()), "physical": seal(physical())}


LOG = b"""\
fzkml-test: ktest.vm.wx-walk pass
fzkml-test: ktest.vm.guard-page-faults pass
fzkml-test: ktest.cpu.stack-overflow-double-fault pass
fzkml-test: ktest.vm.write-text-faults fail
"""


def specified(state: str = "CURRENT", **changes: Any) -> Record:
    """As if somebody had compared the decision records of the synthetic commit."""
    item = specification("a" * 40, lambda path: None, created_at=NOW)
    for row in item["payload"]["controls"]:
        row.update({"state": state, "changed": []})
    item["payload"].update(changes)
    return reseal(item)


def observe(control: str, where: str = "emulator", **changes: Any) -> Record:
    spec = CONTROLS[control]
    return observation(**{
        "control": control, "cases": cases_of(control), "result": "HELD", "environment": where, "kernel": KERNEL,
        "machine": WHERE[where], "device_profile": PROFILE if spec["device"] else None,
        "evidence": RUNS[where]["envelope"]["digest"], "created_at": NOW,
        "stimulus": spec.get("stimulus", "none"), **changes})


def table(where: str = "emulator", **changes: Any) -> Record:
    return matrix(**{
        "kernel": KERNEL, "machine": WHERE[where], "environment": where,
        "device_profile": PROFILE, "created_at": NOW, "boards": MEASURED, "runs": [RUNS[where]],
        "specified": specified(), **changes})


def old(item: Record) -> Record:
    """The same observation in format 1.0.0, which named neither cases nor specification."""
    item = tampered(item, schema_version="1.0.0")
    del item["payload"]["cases"], item["payload"]["specification"]
    return reseal(item)


def build() -> dict[str, bytes]:
    held = observe("wx_exclusive")
    violated = observe("ipc_rights_checked", result="VIOLATED")
    run = seal(emulator(serial=sha256(LOG)))
    old_table = tampered(table(), schema_version="1.0.0")
    del old_table["payload"]["source_commit"]
    for row in old_table["payload"]["controls"]:
        del row["missing"], row["specification"]
    return {
        "valid/control-held-1-0.json": encode(old(held)),
        "valid/matrix-1-0.json": encode(reseal(old_table)),
        "valid/specification-missing.json": encode(specification("a" * 40, lambda path: None, created_at=NOW)),
        "valid/matrix-from-serial.json": encode(table(
            runs=[run], observations=from_serial(run, LOG, created_at=NOW))),
        "invalid/schema_violation--control-without-cases.json": encode(tampered(held, cases=[])),
        "valid/control-held.json": encode(held),
        "valid/control-violated.json": encode(violated),
        "valid/matrix-boot-only.json": encode(table()),
        "valid/matrix-mixed.json": encode(table(observations=[held, violated], not_run=["quota_enforced"])),
        "valid/matrix-physical-boot-only.json": encode(table("physical")),
        "invalid/schema_violation--boot-as-control-result.json": encode(tampered(held, result="BOOTED")),
        "invalid/schema_violation--host-matrix.json": encode(tampered(table(), environment="host")),
    }
