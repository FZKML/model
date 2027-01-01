"""A record shows the level it reached on its own machine, and no more (#34)."""

import hashlib
import unittest
from typing import Any

from fzkml_common import Record
from gen.machine import (BOARD, IMAGE, KERNEL, MEASURED, PINS, TARGET, built, emulator, file_on, physical,
                         seal, stub, tampered, told)
from gen.native import native
from os_assurance.boot import MILESTONES, applies_to, classify, from_os_record, same_kernel
from os_assurance.boot.dossier import AXES, require
from os_assurance.boot.serial import from_os_run, read_serial
from os_assurance.conformance import run as workload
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
            "source_revision": "a" * 40, "source_tree_clean": True, "expected_outcome": "pass", "exit": {"timed_out": False},
            "panic": {"detected": False, "message": "private text"},
            "artifacts": [{"role": "kernel", "sha256": "1" * 64, "path": "/home/someone/kernel"},
                          {"role": "disk-image", "sha256": "2" * 64, "path": "/home/someone/image"}],
            "machine": {"emulator": "qemu", "emulator_version": "9.0", "machine_type": "q35", "accel": "tcg"},
            "firmware": {"name": "OVMF", "version": "synthetic", "pinned": True,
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

    def test_what_the_os_records_about_a_run_is_kept(self) -> None:
        dirty = self.source(source_tree_clean=False)
        dirty["firmware"]["pinned"] = False
        reasons = classify(seal(self.project(dirty)), created_at=NOW)["envelope"]["decision"]["reasons"]
        self.assertLessEqual({"source_not_clean", "firmware_not_pinned"}, set(reasons))
        # A kernel that stops on a damaged input did well, but did not show a boot.
        refused = self.source(outcome="fail", expected_outcome="fail", tests=[])
        found = classify(seal(self.project(refused, milestones=MILESTONES[:5])), created_at=NOW,
                         acceptance=Accepts())["envelope"]["decision"]
        self.assertEqual(found["outcome"], "NO_DECISION")
        self.assertIn("negative_test", found["reasons"])
        self.refused("malformed_metadata", self.project, self.source(expected_outcome="maybe"))
        self.refused("unsupported_version", seal, {**emulator(), "schema_version": "1.2.0"})


LOG = """\
\x1b[2J\x1b[01;01HBdsDxe: starting Boot0001 "synthetic"\r
fzkml-boot-uefi 0.0.0
kernel-sha256 {digest}
loader: kernel 0x1000+0x2000 entry 0x0, 3 map entries; entering kernel
FZKML kernel 0.0.0 (source aaaaaaaaaaaa)
cpu: nx on wp on
frames: span 0x0-0x1000
vm: kernel tables at 0x1000: 1
vm: running on guarded stack 0x1-0x2
apic: xapic id 0
fzkml-test: ktest.one pass
ktest: 1 passed, 0 failed
""".format(digest="1" * 64)


class Serial(ContractTest):
    """The log shows the milestones. Nobody has to be believed about them."""

    def run_of(self, text: str = LOG, **changes: Any) -> dict[str, Any]:
        log = text.encode()
        source = OsRecord().source(
            tests=[{"outcome": "pass"}],
            serial={"sha256": hashlib.sha256(log).hexdigest(), "bytes": len(log), "path": "serial.log"})
        return from_os_run({**source, **changes}, log, kernel_built=KERNEL, image_manifest=IMAGE, target=TARGET)

    def test_a_whole_boot(self) -> None:
        body = self.run_of()
        self.assertEqual((tuple(body["milestones"]), body["kernel"]["loader"]), (MILESTONES, KERNEL))
        self.assertEqual(classify(seal(body), created_at=NOW)["payload"]["level"], "FUNCTIONAL_MILESTONES")
        self.assertEqual(read_serial(LOG.encode(), "uefi")["milestones"], list(MILESTONES))
        self.assertEqual(read_serial(LOG.encode(), "seabios")["milestones"][:1], ["kernel_digest"])

    def test_the_log_and_the_record_have_to_agree(self) -> None:
        self.refused("serial_mismatch", self.run_of, serial={"sha256": "4" * 64, "bytes": len(LOG)})
        self.refused("serial_mismatch", self.run_of,
                     serial={"sha256": hashlib.sha256(LOG.encode()).hexdigest(), "bytes": 1})
        self.refused("serial_contradicts_record", self.run_of, LOG + "fzkml-panic: synthetic\n")
        self.refused("serial_contradicts_record", self.run_of, panic={"detected": True})
        self.refused("serial_contradicts_record", self.run_of, LOG.replace("one pass", "one fail"))
        self.refused("serial_contradicts_record", self.run_of, LOG.replace("1 passed", "2 passed"))
        self.refused("kernel_digest_conflict", lambda: seal(self.run_of(LOG.replace("1" * 64, "9" * 64))))
        self.refused("malformed_metadata", self.run_of, serial=None)
        self.refused("unknown_firmware_path", read_serial, b"", "coreboot")
        self.refused("too_large", read_serial, b"x" * ((8 << 20) + 1), "ovmf")

    def test_a_reset_loop_and_a_wrong_order(self) -> None:
        self.assertEqual(self.run_of(LOG + "fzkml-boot-uefi 0.0.0\n")["termination"], "reset")
        # What the second pass reaches is not credited to the first.
        first, second = LOG.split("cpu: nx")
        again = read_serial((first + first + "cpu: nx" + second).encode(), "ovmf")
        self.assertEqual((len(again["milestones"]), again["restarted"]), (5, True))
        lines = LOG.splitlines()
        lines[5], lines[6] = lines[6], lines[5]
        self.refused("milestone_out_of_order", lambda: seal(self.run_of("\n".join(lines))))

    def test_one_named_test_prints_no_summary(self) -> None:
        body = self.run_of(LOG.replace("ktest: 1 passed, 0 failed\n", ""))
        found = classify(seal(body), created_at=NOW)["payload"]
        self.assertEqual((found["level"], found["next_missing"]), ("KERNEL_ENTRY", "test_summary"))
        silent = {"built": KERNEL, "image": KERNEL, "loader": None}
        self.refused("tests_without_summary", seal, told(emulator(milestones=["firmware_handoff"], kernel=silent)))


class Dossier(ContractTest):
    """Each question has its own answer, about one commit, kernel, target and firmware."""

    def states(self, *bodies: dict[str, Any], **changes: Any) -> dict[str, str]:
        return {row["axis"]: row["state"] for row in file_on(*bodies, **changes)["payload"]["axes"]}

    def why(self, body: dict[str, Any], **changes: Any) -> list[str]:
        found = file_on(body, **changes)["payload"]
        self.assertFalse({"OBSERVED", "ACCEPTED"} & {row["state"] for row in found["axes"]})
        return list(found["excluded"][0]["reasons"])

    def test_nothing_answers_nothing(self) -> None:
        self.assertEqual(self.states(), dict.fromkeys(AXES, "ABSENT"))
        self.assertEqual(file_on()["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_one_answer_is_not_another(self) -> None:
        tool = {**built("executed"), "payload_class": "host_tool", "kernel": None, "termination": "completed",
                "tests": {"passed": 4, "failed": 0}, "target": "x86_64-unknown-linux-gnu"}
        emulated = {"emulator_boot", "boot_milestones", "firmware_configuration"}
        for body, expected in (
            (built("compiled"), {"compilation"}), (built("linked"), {"compilation"}), (tool, {"hosted_tests"}),
            (emulator(), emulated), (physical(), {"hardware_identity", "physical_observation"}),
            (emulator(milestones=list(MILESTONES[:6]), tests={"passed": 0, "failed": 0}),
             emulated - {"boot_milestones"}),
            (emulator(milestones=list(MILESTONES[:4]), tests={"passed": 0, "failed": 0}),
             {"firmware_configuration"}),
        ):
            found = self.states(told(body), boards=MEASURED)
            self.assertEqual({axis for axis, state in found.items() if state == "OBSERVED"}, expected)
            self.assertEqual({state for axis, state in found.items() if axis not in expected}, {"ABSENT"})

    def test_a_record_about_something_else(self) -> None:
        other = {"built": digest("9"), "image": digest("9"), "loader": digest("9")}
        for body, reason in (
            (told(emulator(source_commit="b" * 40)), "kernel_revision_changed"),
            (told(emulator(target="aarch64-unknown-none")), "target_mismatch"),
            (told(emulator(kernel=other), source_clean=False), "kernel_digest_changed"),
            (told(emulator(), source_clean=False), "source_not_clean"), (emulator(), "source_state_unknown"),
            (told(emulator(), pinned=False), "firmware_not_pinned"),
            (told(emulator(), expected_failure=True), "negative_test"), (told(stub()), "not_a_kernel"),
        ):
            self.assertIn(reason, self.why(body))
        self.assertEqual(self.states(told(emulator(source_commit="b" * 40)))["emulator_boot"], "STALE")

    def test_stale_firmware(self) -> None:
        old = {"family": "ovmf", "revision": "synthetic-ovmf", "digest": digest("8")}
        self.assertEqual(self.why(told(emulator(firmware=old))), ["firmware_stale"])
        # The same bytes under another name, or a name without bytes, is not the pinned firmware either.
        named = {"family": "ovmf", "revision": "other", "digest": digest("3")}
        self.assertEqual(self.why(told(emulator(firmware=named))), ["firmware_stale"])
        self.assertEqual(self.why(told(emulator(firmware={**old, "digest": None}))), ["firmware_digest_missing"])
        self.assertEqual(self.why(told(emulator()), firmware={"seabios": PINS["seabios"]}), ["firmware_not_expected"])
        updated = {"ref-synthetic-01": {**MEASURED["ref-synthetic-01"], "firmware_revision": "2.0"}}
        self.assertEqual(self.why(told(physical()), boards=updated), ["firmware_stale"])
        self.refused("unknown_firmware_path", file_on, firmware={"vendor": PINS["ovmf"]})

    def test_an_unknown_board_shows_nothing(self) -> None:
        found = file_on(told(physical()))["payload"]
        rows = {row["axis"]: row for row in found["axes"]}
        self.assertEqual((rows["hardware_identity"]["state"], rows["physical_observation"]["state"]),
                         ("ABSENT", "ABSENT"))
        self.assertEqual(rows["hardware_identity"]["reasons"], ["board_not_measured"])

    def test_a_known_board_whose_kernel_never_spoke(self) -> None:
        silent = {"built": KERNEL, "image": KERNEL, "loader": None}
        body = told(physical(milestones=[], kernel=silent, tests={"passed": 0, "failed": 0}))
        found = self.states(body, boards=MEASURED)
        self.assertEqual((found["hardware_identity"], found["physical_observation"]), ("OBSERVED", "ABSENT"))

    def test_failure_and_conflict(self) -> None:
        broken = told(emulator(tests={"passed": 1, "failed": 1}))
        self.assertEqual(self.states(broken)["boot_milestones"], "FAILED")
        self.assertEqual(self.states(broken, told(emulator()))["boot_milestones"], "CONFLICTING")
        self.assertEqual(file_on(broken)["envelope"]["decision"]["outcome"], "FAIL")
        rebuilt = {"built": digest("9"), "image": None, "loader": None}
        rows = file_on(told(built("linked")), told({**built("linked"), "kernel": rebuilt}))["payload"]["axes"]
        self.assertEqual((rows[0]["state"], rows[0]["reasons"]), ("CONFLICTING", ["kernel_not_reproduced"]))

    def test_a_workload_belongs_to_a_run_that_counts(self) -> None:
        machine = seal(told(emulator()))
        def result(**changes: Any) -> Record:
            return workload(native(machine_evidence=machine["envelope"]["digest"], **changes), created_at=NOW,
                            subject="synthetic:native")

        def state(record: Record, **changes: Any) -> str:
            rows = file_on(**{"evidence": [machine], "workloads": [record], **changes})["payload"]["axes"]
            return str(next(row["state"] for row in rows if row["axis"] == "native_workload"))

        self.assertEqual(state(result()), "OBSERVED")
        self.assertEqual(state(result(), source_commit="b" * 40), "STALE")
        self.assertEqual(state(result(outcome="ERROR", code="synthetic-error", outputs=[])), "FAILED")
        backend = {"id": "scalar", "kind": "scalar", "target": "x86_64-unknown-uefi"}
        self.assertEqual(state(result(backend=backend)), "STALE")
        early = seal(told(emulator(milestones=list(MILESTONES[:4]), tests={"passed": 0, "failed": 0})))
        self.assertEqual(state(workload(native(machine_evidence=early["envelope"]["digest"]), created_at=NOW,
                                        subject="synthetic:native"), evidence=[early]), "STALE")
        self.refused("unknown_kind", state, note())
        self.refused("unknown_kind", file_on, evidence=[note()])

    def test_native_claim_requires_a_matching_completed_machine_run(self) -> None:
        for body, environment, reason in (
            (emulator(), "physical", "environment_mismatch"),
            (emulator(termination="timeout"), "emulator", "run_failed"),
            (emulator(termination="reset"), "emulator", "run_failed"),
            (emulator(tests={"passed": 1, "failed": 1}), "emulator", "run_failed"),
            (physical(), "physical", "board_not_measured"),
        ):
            with self.subTest(environment=environment, reason=reason):
                machine = seal(told(body))
                result = workload(native(environment=environment, machine_evidence=machine["envelope"]["digest"]),
                                  created_at=NOW, subject="synthetic:native")
                found = file_on(evidence=[machine], workloads=[result], acceptance=Accepts())["payload"]
                axis = next(row for row in found["axes"] if row["axis"] == "native_workload")
                self.assertEqual((axis["state"], axis["evidence"]), ("STALE", []))
                self.assertIn(reason, found["excluded"][0]["reasons"])

    def test_acceptance_of_every_answer(self) -> None:
        everything = (told(built("linked")), told(emulator()), told(physical()))
        found = file_on(*everything, boards=MEASURED, acceptance=Accepts())
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")  # No hosted test, no workload.
        self.assertEqual({row["state"] for row in found["payload"]["axes"]}, {"ACCEPTED", "ABSENT"})

    def test_a_claim_has_to_be_answered_here(self) -> None:
        found = file_on(told(emulator()))
        same = {"source_commit": "a" * 40, "kernel": KERNEL, "target": TARGET}
        require(found, "emulator_boot", **same)
        for axis in ("physical_observation", "compilation", "native_workload"):
            self.refused("claim_exceeds_evidence", require, found, axis, **same)
        for change, code in (({"source_commit": "b" * 40}, "kernel_revision_changed"),
                             ({"kernel": digest("9")}, "kernel_digest_changed"),
                             ({"target": "x86_64-unknown-uefi"}, "target_mismatch")):
            self.refused(code, require, found, "emulator_boot", **{**same, **change})
        self.refused("unknown_axis", require, found, "production", **same)
        self.refused("unknown_kind", require, note(), "emulator_boot", **same)


if __name__ == "__main__":
    unittest.main()
