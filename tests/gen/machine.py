"""Synthetic builds and boots (#34). No machine, kernel or board here is real."""

from typing import Any

from fzkml_common import Record
from os_assurance.boot import MILESTONES, classify, record
from os_assurance.boot.dossier import dossier
from support import NOW, copy, digest, encode, reseal

KERNEL, IMAGE = digest("1"), digest("2")
TARGET = "x86_64-unknown-none"
BOARD = {"machine_id": "ref-synthetic-01", "vendor": "Synthetic Boards", "model": "SB-1",
         "firmware_revision": "1.0", "operator": "role:synthetic-operator",
         "procedure": "procedure-1", "provenance": digest("7")}
MEASURED = {"ref-synthetic-01": {"vendor": "Synthetic Boards", "model": "SB-1", "firmware_revision": "1.0"}}


def emulator(**changes: Any) -> dict[str, Any]:
    return {
        "environment": "emulator", "payload_class": "kernel", "stage": "executed",
        "source_commit": "a" * 40, "target": TARGET,
        "image": {"manifest": IMAGE, "observed": IMAGE},
        "kernel": {"built": KERNEL, "image": KERNEL, "loader": KERNEL}, "loader": "synthetic-loader",
        "firmware": {"family": "ovmf", "revision": "synthetic-ovmf", "digest": digest("3")},
        "emulator": {"name": "qemu", "version": "9.0", "machine_type": "q35", "accelerator": "tcg"},
        "board": None, "harness": {"name": "synthetic-harness", "version": "1.0.0"},
        "serial": digest("4"), "milestones": list(MILESTONES), "termination": "completed",
        "tests": {"passed": 3, "failed": 0}, **changes,
    }


def physical(**changes: Any) -> dict[str, Any]:
    return emulator(**{
        "environment": "physical", "emulator": None, "board": dict(BOARD),
        "firmware": {"family": "vendor", "revision": "1.0", "digest": None}, **changes})


def stub(**changes: Any) -> dict[str, Any]:
    return emulator(**{"payload_class": "test_stub", "kernel": None, "milestones": list(MILESTONES[:2]),
                       "tests": {"passed": 0, "failed": 0}, **changes})


def built(stage: str) -> dict[str, Any]:
    return emulator(environment="host", stage=stage, image=None, loader=None, firmware=None, emulator=None,
                    serial=None, milestones=[], termination=None, tests={"passed": 0, "failed": 0},
                    kernel={"built": KERNEL, "image": None, "loader": None})


def seal(body: dict[str, Any], subject: str = "synthetic:machine") -> Record:
    return record(body, created_at=NOW, subject=subject)


PINS = {"ovmf": {"revision": "synthetic-ovmf", "digest": digest("3")},
        "seabios": {"revision": "synthetic-seabios", "digest": digest("5")}}


def told(body: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """The same observation in format 1.1.0, from a clean tree with pinned firmware."""
    return {**body, "schema_version": "1.1.0", "source_clean": True, "pinned": True, "expected_failure": False,
            **changes}


def file_on(*bodies: dict[str, Any], **changes: Any) -> Record:
    """A dossier on the synthetic kernel."""
    options: dict[str, Any] = {"source_commit": "a" * 40, "kernel": KERNEL, "target": TARGET, "firmware": PINS,
                               "created_at": NOW, "evidence": [seal(body) for body in bodies]}
    return dossier(**{**options, **changes})


def tampered(item: Record, **changes: Any) -> Record:
    """An intact envelope around a changed payload."""
    item = copy(item)
    item["payload"].update(changes)
    return reseal(item)


def build() -> dict[str, bytes]:
    samples = {
        "host-compilation": built("compiled"), "target-linking": built("linked"), "stub": stub(),
        "emulator": emulator(), "bios": emulator(
            firmware={"family": "seabios", "revision": "synthetic-seabios", "digest": digest("5")}),
        "partial-boot": emulator(milestones=list(MILESTONES[:6]), termination="timeout",
                                 tests={"passed": 0, "failed": 0}),
        "physical": physical(),
    }
    sealed = {name: seal(body, f"synthetic:{name}") for name, body in samples.items()}
    current = [told(body) for name, body in samples.items() if name in ("target-linking", "emulator", "bios")]
    return {
        "valid/emulator-1-1.json": encode(seal(told(emulator()), "synthetic:emulator")),
        "valid/negative-test.json": encode(seal(told(
            emulator(milestones=list(MILESTONES[:5]), termination="error", tests={"passed": 0, "failed": 0}),
            expected_failure=True), "synthetic:negative")),
        "valid/dossier.json": encode(file_on(*current)),
        "valid/dossier-stale.json": encode(file_on(*current, source_commit="b" * 40)),
        "invalid/schema_violation--dossier-with-an-axis-missing.json": encode(
            tampered(file_on(), axes=file_on()["payload"]["axes"][1:])),
        **{f"valid/{name}.json": encode(item) for name, item in sealed.items()},
        **{f"valid/{name}-classification.json": encode(classify(item, created_at=NOW))
           for name, item in sealed.items()},
        "invalid/schema_violation--unknown-milestone.json": encode(
            tampered(sealed["emulator"], milestones=["power_on"])),
    }
