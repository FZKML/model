"""A record shows the level it reached on its own machine, and no more (#34)."""

import unittest
from typing import Any

from fzkml_common import Record
from gen.machine import (BOARD, IMAGE, KERNEL, MEASURED, TARGET, built, emulator, physical, seal, stub,
                         tampered)
from os_assurance.boot import MILESTONES, applies_to, classify, from_os_record, same_kernel
from support import NOW, ContractTest, digest, note


class Accepts:
    def accepts(self, record: Record) -> bool:
        return True


class Machine(ContractTest):
    def classified(self, body: dict[str, Any], **options: Any) -> tuple[dict[str, Any], str, set[str]]:
        found = classify(seal(body), created_at=NOW, **options)
        decision = found["envelope"]["decision"]
        return found["payload"], decision["outcome"], set(decision["reasons"])

    def test_levels(self) -> None:
        silent = {"built": KERNEL, "image": KERNEL, "loader": None}
        for body, level in (
            (built("compiled"), "HOST_COMPILATION"), (built("linked"), "TARGET_LINKING"),
            (stub(), "STUB_EXECUTION"),
            (emulator(milestones=["firmware_handoff"], kernel=silent, tests={"passed": 0, "failed": 0}),
             "EMULATOR_BOOT"),
            (emulator(milestones=list(MILESTONES[:5]), tests={"passed": 0, "failed": 0}), "KERNEL_ENTRY"),
            (emulator(), "FUNCTIONAL_MILESTONES"), (physical(), "PHYSICAL_OBSERVATION"),
            (emulator(milestones=[], kernel=silent, tests={"passed": 0, "failed": 0}), None),
            ({**built("linked"), "payload_class": "host_tool", "kernel": None}, "HOST_COMPILATION"),
        ):
            found, outcome, _ = self.classified(body)
            self.assertEqual((found["level"], outcome), (level, "NO_DECISION"))
            self.assertLessEqual({"isolation", "security", "other_machines"}, set(found["exclusions"]))
            self.assertEqual("physical_hardware" in found["exclusions"], level != "PHYSICAL_OBSERVATION")

    def test_gaps_in_the_milestones_are_not_functional(self) -> None:
        reached = [name for name in MILESTONES if name != "nx_enabled"]
        found, _, _ = self.classified(emulator(milestones=reached))
        self.assertEqual((found["level"], found["next_missing"]), ("KERNEL_ENTRY", "nx_enabled"))

    def test_claim_above_the_evidence_fails(self) -> None:
        for body, claim in ((built("compiled"), "TARGET_LINKING"), (built("linked"), "EMULATOR_BOOT"),
                            (stub(), "KERNEL_ENTRY"), (emulator(), "PHYSICAL_OBSERVATION"),
                            (physical(), "FUNCTIONAL_MILESTONES")):
            _, outcome, reasons = self.classified(body, claimed=claim, acceptance=Accepts())
            self.assertEqual(outcome, "FAIL")
            self.assertIn("claim_exceeds_evidence", reasons)
        self.assertEqual(self.classified(emulator(), claimed="KERNEL_ENTRY", acceptance=Accepts())[1], "PASS")
        self.refused("unknown_level", self.classified, emulator(), claimed="PRODUCTION")

    def test_mislabelled_emulator(self) -> None:
        for body in (physical(board={**BOARD, "vendor": "QEMU"}),
                     physical(board={**BOARD, "model": "Standard PC, KVM"}),
                     physical(harness={"name": "run-qemu", "version": "1.0.0"}), physical(firmware=None)):
            self.refused("emulator_as_physical", seal, body)
        for body in (physical(emulator=emulator()["emulator"]), emulator(board=dict(BOARD)),
                     emulator(environment="physical"), emulator(emulator=None),
                     {**built("compiled"), "environment": "emulator"}, {**stub(), "termination": None}):
            self.refused("environment_mismatch", seal, body)

    def test_emulator_named_in_any_board_field(self) -> None:
        for change in ({"machine_id": "qemu-q35-01"}, {"vendor": "VMware, Inc."}, {"model": "VirtualBox"},
                       {"vendor": "Xen"}, {"vendor": "innotek GmbH"}, {"procedure": "qemu-system-x86_64-guest"},
                       {"operator": "role:qemu-runner"}, {"vendor": "Amazon EC2"},
                       {"model": "Google Compute Engine"}, {"vendor": "OpenStack"}):
            self.refused("emulator_as_physical", seal, physical(board={**BOARD, **change}))
        harness = {"name": "synthetic", "version": "qemu-9.0"}
        self.refused("emulator_as_physical", seal, physical(harness=harness))
        ovmf = {"family": "ovmf", "revision": "1.0", "digest": None}
        self.refused("emulator_as_physical", seal, physical(firmware=ovmf))

    def test_physical_needs_a_kernel_that_spoke(self) -> None:
        silent = {"built": KERNEL, "image": KERNEL, "loader": None}
        none = {"passed": 0, "failed": 0}
        found, outcome, reasons = self.classified(
            physical(milestones=[], kernel=silent, tests=none), boards=MEASURED, acceptance=Accepts())
        self.assertEqual((found["level"], outcome), (None, "NO_DECISION"))
        self.assertIn("kernel_not_observed", reasons)
        _, outcome, reasons = self.classified(physical(tests=none), boards=MEASURED, acceptance=Accepts())
        self.assertEqual((outcome, reasons), ("NO_DECISION", {"no_test_passed"}))
        self.refused("kernel_digest_not_observed", seal, emulator(milestones=[], tests=none))

    def test_conflicting_digests(self) -> None:
        self.refused("image_digest_conflict", seal,
                     emulator(image={"manifest": IMAGE, "observed": digest("9")}))
        for key in ("image", "loader"):
            self.refused("kernel_digest_conflict", seal,
                         emulator(kernel={"built": KERNEL, "image": KERNEL, "loader": KERNEL, key: digest("9")}))
        for missing in ("image", "firmware", "serial", "kernel"):
            self.refused("unbound_run", seal, emulator(**{missing: None}))

    def test_milestone_order(self) -> None:
        swapped = list(MILESTONES)
        swapped[5], swapped[6] = swapped[6], swapped[5]
        self.refused("milestone_out_of_order", seal, emulator(milestones=swapped))
        self.refused("milestone_repeated", seal, emulator(milestones=[*MILESTONES[:5], *MILESTONES[:5]]))
        self.refused("milestone_without_boot", seal, {**built("linked"), "milestones": ["loader_banner"]})
        self.refused("tests_without_summary", seal, emulator(milestones=list(MILESTONES[:10])))

    def test_stub_is_not_a_kernel(self) -> None:
        self.refused("stub_as_kernel", seal, stub(milestones=list(MILESTONES[:4])))
        self.refused("stub_as_kernel", seal, emulator(payload_class="test_stub"))

    def test_an_intact_envelope_is_checked_again(self) -> None:
        bad = tampered(seal(emulator()), image={"manifest": IMAGE, "observed": digest("9")})
        self.refused("image_digest_conflict", classify, bad, created_at=NOW)
        self.refused("image_digest_conflict", same_kernel, bad, bad)
        self.refused("unknown_kind", classify, note(), created_at=NOW)

    def test_failed_and_partial_runs(self) -> None:
        for ended, outcome in (("panic", "FAIL"), ("timeout", "NO_DECISION"), ("reset", "NO_DECISION")):
            found, result, reasons = self.classified(emulator(termination=ended), acceptance=Accepts())
            self.assertEqual((found["level"], result), ("KERNEL_ENTRY", outcome))
            self.assertIn(f"run_ended_in_{ended}", reasons)
        self.assertEqual(self.classified(emulator(tests={"passed": 1, "failed": 1}))[1], "FAIL")

    def test_wrong_machine(self) -> None:
        accept = {"acceptance": Accepts()}
        self.assertEqual(self.classified(physical(), boards=MEASURED, **accept)[1], "PASS")
        self.assertEqual(self.classified(physical(), **accept)[1:], ("NO_DECISION", {"board_not_measured"}))
        other = {**BOARD, "model": "SB-2"}
        self.assertEqual(self.classified(physical(board=other), boards=MEASURED, **accept)[1:],
                         ("NO_DECISION", {"wrong_machine"}))
        self.refused("firmware_mismatch", seal, physical(board={**BOARD, "firmware_revision": "1.1"}))
        unsigned = physical(board={**BOARD, "provenance": None})
        self.assertIn("provenance_missing", self.classified(unsigned, boards=MEASURED, **accept)[2])

    def test_a_result_is_not_inherited(self) -> None:
        found = classify(seal(physical()), created_at=NOW)
        same = {"machine": "ref-synthetic-01", "firmware": "1.0", "kernel": KERNEL}
        self.assertTrue(applies_to(found, **same))
        for change in ({"machine": "ref-synthetic-02"}, {"firmware": "1.1"}, {"kernel": digest("9")}):
            self.assertFalse(applies_to(found, **{**same, **change}))

    def test_two_firmware_paths(self) -> None:
        bios = {"family": "seabios", "revision": "synthetic", "digest": None}
        uefi = seal(emulator())
        self.assertIs(same_kernel(uefi, seal(emulator(firmware=bios)))["same_kernel"], True)
        silent = {"built": KERNEL, "image": KERNEL, "loader": None}
        self.assertIsNone(same_kernel(uefi, seal(emulator(firmware=bios, kernel=silent)))["same_kernel"])
        rebuilt = dict.fromkeys(("built", "image", "loader"), digest("9"))
        self.assertIs(same_kernel(uefi, seal(emulator(firmware=bios, kernel=rebuilt)))["same_kernel"], False)
        self.refused("same_firmware_path", same_kernel, uefi, uefi)
        self.refused("stub_as_kernel", same_kernel, uefi, seal(stub()))
        self.refused("host_only_execution", same_kernel, uefi, seal(built("linked")))
        self.refused("unknown_kind", applies_to, note(), machine="x", firmware="x", kernel=KERNEL)


class OsRecord(ContractTest):
    def source(self, **changes: Any) -> dict[str, Any]:
        """The fields the projection reads from an fzkml-os evidence-v1 record."""
        return {
            "schema_version": "1.1.0", "record_kind": "emulator", "payload": "kernel", "outcome": "pass",
            "source_revision": "a" * 40, "exit": {"timed_out": False},
            "panic": {"detected": False, "message": "private text"},
            "artifacts": [{"role": "kernel", "sha256": "1" * 64, "path": "/home/someone/kernel"},
                          {"role": "disk-image", "sha256": "2" * 64, "path": "/home/someone/image"}],
            "machine": {"emulator": "qemu", "emulator_version": "9.0", "machine_type": "q35", "accel": "tcg"},
            "firmware": {"name": "OVMF", "version": "synthetic",
                         "files": [{"role": "code", "sha256": "3" * 64}]},
            "environment": {"harness": "synthetic-harness", "harness_version": "1.0.0"},
            "serial": {"sha256": "4" * 64}, "tests": [{"outcome": "pass"}, {"outcome": "skip"}], **changes,
        }

    def project(self, source: dict[str, Any], **changes: Any) -> dict[str, Any]:
        return from_os_record(source, **{"kernel_built": KERNEL, "milestones": MILESTONES,
                                         "image_manifest": IMAGE, "target": TARGET, **changes})

    def test_projection_drops_paths_and_messages(self) -> None:
        record = seal(self.project(self.source()))
        self.assertEqual(classify(record, created_at=NOW)["payload"]["level"], "FUNCTIONAL_MILESTONES")
        self.assertNotIn("someone", str(record))
        self.assertNotIn("private text", str(record))

    def test_refusals(self) -> None:
        self.refused("unsupported_version", self.project, self.source(schema_version="2.0.0"))
        self.refused("malformed_metadata", self.project, self.source(machine=None))
        self.refused("unbound_run", self.project, self.source(artifacts=[]))
        self.refused("image_digest_conflict", seal, self.project(self.source(), image_manifest=digest("9")))
        self.refused("stub_as_kernel", seal, self.project(self.source(payload="test-stub")))
        for change in ({"payload": "other"}, {"record_kind": "cloud"}, {"outcome": "maybe"}):
            self.refused("malformed_metadata", self.project, self.source(**change))
        self.refused("malformed_metadata", from_os_record, None, kernel_built=None, milestones=[],
                     image_manifest=IMAGE, target=TARGET)
        bad = self.project(self.source(outcome="fail", tests=[{"outcome": "timeout"}, {"outcome": "pass"}]))
        self.assertEqual((bad["termination"], bad["tests"]), ("error", {"passed": 1, "failed": 1}))
        ended = self.project(self.source(panic={"detected": True}))["termination"]
        self.assertEqual(ended, "panic")


if __name__ == "__main__":
    unittest.main()
