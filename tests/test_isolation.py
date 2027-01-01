"""Each control needs its own evidence. A boot is evidence for none (#35)."""

import unittest
from typing import Any

from fzkml_common import Record, sha256
from gen.isolation import KERNEL, LOG, RUNS, observe, old, specified, table
from gen.machine import BOARD, MEASURED, emulator, physical, seal, stub, tampered, told
from os_assurance.isolation import BOUNDARIES, CASES, CONTROLS, from_serial, matrix, specification
from os_assurance.isolation.specification import cases_of, digest_of, section
from support import NOW, ContractTest, digest, note


class Accepts:
    def accepts(self, record: Record) -> bool:
        return True


def states(record: Record) -> dict[str, str]:
    return {row["control"]: row["state"] for row in record["payload"]["controls"]}


def reasons(record: Record, control: str) -> list[str]:
    return next(row["reasons"] for row in record["payload"]["controls"] if row["control"] == control)


class Isolation(ContractTest):
    def test_every_boundary_has_a_control(self) -> None:
        self.assertEqual({item["boundary"] for item in CONTROLS.values()}, set(BOUNDARIES))

    def test_a_boot_shows_nothing_even_when_accepted(self) -> None:
        for environment in ("emulator", "physical"):
            found = table(environment, acceptance=Accepts())
            self.assertEqual(set(states(found).values()), {"UNKNOWN"})
            self.assertEqual({row["state"] for row in found["payload"]["boundaries"]}, {"UNKNOWN"})
            self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_five_states_stay_apart(self) -> None:
        held, violated = observe("wx_exclusive"), observe("ipc_rights_checked", result="VIOLATED")
        found = table(observations=[held, violated], not_run=["quota_enforced"])
        self.assertEqual([states(found)[name] for name in (
            "wx_exclusive", "ipc_rights_checked", "quota_enforced", "rights_never_grow")],
            ["DEMONSTRATED", "FAILED", "UNMEASURED", "UNKNOWN"])
        self.assertEqual(found["envelope"]["decision"]["outcome"], "FAIL")
        accepted = table(observations=[held], acceptance=Accepts())
        self.assertEqual(states(accepted)["wx_exclusive"], "INDEPENDENTLY_VERIFIED")
        # One control never lifts its boundary past the others.
        self.assertEqual(accepted["payload"]["boundaries"][0], {"boundary": "address_space", "state": "UNKNOWN"})

    def test_one_violation_outweighs_a_pass(self) -> None:
        both = [observe("wx_exclusive"), observe("wx_exclusive", result="VIOLATED")]
        self.assertEqual(states(table(observations=both, acceptance=Accepts()))["wx_exclusive"], "FAILED")

    def test_a_violation_without_its_run_still_stops_a_pass(self) -> None:
        item = observe("wx_exclusive", result="VIOLATED", evidence=digest("9"))
        found = table(observations=[observe("wx_exclusive"), item], acceptance=Accepts())
        self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
        self.assertIn("violation_unconfirmed", reasons(found, "wx_exclusive"))

    def test_a_run_that_never_reached_the_kernel_shows_no_control(self) -> None:
        silent = {"built": KERNEL, "image": KERNEL, "loader": None}
        run = seal(emulator(milestones=[], kernel=silent, termination="timeout", tests={"passed": 0, "failed": 0}))
        item = observe("wx_exclusive", evidence=run["envelope"]["digest"])
        found = table(observations=[item], runs=[run], acceptance=Accepts())
        self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
        self.assertIn("kernel_not_reached", reasons(found, "wx_exclusive"))
        self.refused("host_only_execution", table, environment="host")

    def test_a_troubled_run_shows_violations_only(self) -> None:
        for where, body, options, reason in (
            ("emulator", emulator(termination="panic", tests={"passed": 0, "failed": 3}), {}, "run_failed"),
            ("emulator", emulator(tests={"passed": 1, "failed": 1}), {}, "run_failed"),
            ("physical", physical(), {"boards": None}, "board_not_measured"),
            ("physical", physical(board={**BOARD, "provenance": None}), {}, "provenance_missing"),
        ):
            run = seal(body)
            for result, state in (("HELD", "UNKNOWN"), ("VIOLATED", "FAILED")):
                item = observe("wx_exclusive", where, result=result, evidence=run["envelope"]["digest"])
                found = table(where, observations=[item], runs=[run], acceptance=Accepts(), **options)
                self.assertEqual(states(found)["wx_exclusive"], state)
                self.assertEqual(reason in reasons(found, "wx_exclusive"), result == "HELD")

    def test_evidence_for_something_else_does_not_count(self) -> None:
        item = observe("mmio_window_enforced")
        for change, reason in (({"kernel": digest("9")}, "other_kernel"),
                               ({"machine": "qemu:q35:kvm"}, "other_machine"),
                               ({"device_profile": digest("9")}, "device_profile_changed"),
                               ({"environment": "physical"}, "other_environment"),
                               ({"runs": []}, "run_not_supplied")):
            found = table(observations=[item], **change)
            self.assertEqual(states(found)["mmio_window_enforced"], "UNKNOWN")
            self.assertIn(reason, reasons(found, "mmio_window_enforced"))

    def test_negative_or_unclean_run_cannot_demonstrate_control(self) -> None:
        for change, reason in (({"expected_failure": True}, "negative_test"), ({"source_clean": False}, "source_not_clean")):
            run = seal(told(emulator(), **change))
            item = observe("wx_exclusive", evidence=run["envelope"]["digest"])
            found = table(observations=[item], runs=[run], acceptance=Accepts())
            self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
            self.assertIn(reason, reasons(found, "wx_exclusive"))

    def test_observation_must_be_between_its_run_and_assessment(self) -> None:
        for observed, reason in (("2030-01-02T03:04:04Z", "observation_predates_run"),
                                 ("2030-01-02T03:04:06Z", "observation_from_future")):
            item = observe("wx_exclusive", created_at=observed)
            found = table(observations=[item], acceptance=Accepts())
            self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
            self.assertIn(reason, reasons(found, "wx_exclusive"))

    def test_the_run_must_match_the_observation(self) -> None:
        for body in (stub(), emulator(kernel=dict.fromkeys(("built", "image", "loader"), digest("9")))):
            run = seal(body)
            item = observe("wx_exclusive", evidence=run["envelope"]["digest"])
            found = table(observations=[item], runs=[run])
            self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
            self.assertIn("run_does_not_match", reasons(found, "wx_exclusive"))
        self.refused("milestone_repeated", table, runs=[
            tampered(RUNS["emulator"], milestones=["loader_banner", "loader_banner"])])

    def test_emulator_never_stands_for_hardware(self) -> None:
        for control in ("stray_dma_blocked_physical", "power_cut_consistent"):
            self.refused("physical_evidence_required", observe, control)
        self.refused("emulator_check_on_hardware", observe, "stray_dma_blocked_emulated", "physical")
        self.refused("host_only_execution", observe, "wx_exclusive", environment="host")
        everything = [observe(name) for name, item in CONTROLS.items() if not item["physical"]]
        found = table(observations=everything, acceptance=Accepts())
        self.assertEqual(states(found)["stray_dma_blocked_physical"], "UNKNOWN")
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertNotIn("stray_dma_blocked_emulated", states(table("physical")))

    def test_dma_stays_trusted_until_shown_here(self) -> None:
        self.assertIn("dma_devices", table()["payload"]["trusted"])
        shown = observe("stray_dma_blocked_physical", "physical")
        self.assertIn("dma_devices", table("physical", observations=[shown])["payload"]["trusted"])
        accepted = table("physical", observations=[shown], acceptance=Accepts())["payload"]["trusted"]
        self.assertNotIn("dma_devices", accepted)
        self.assertIn("firmware", accepted)

    def test_a_clean_run_is_not_a_fault_test(self) -> None:
        self.refused("wrong_stimulus", observe, "driver_restart_clean", stimulus="none")
        self.refused("wrong_stimulus", observe, "power_cut_consistent", "physical", stimulus="emulator_stop")
        self.refused("device_profile_required", observe, "irq_not_lost", device_profile=None)
        self.refused("device_profile_required", table,
                     observations=[tampered(observe("irq_not_lost"), device_profile=None)], device_profile=None)
        self.refused("wrong_check", table,
                     observations=[tampered(observe("stray_dma_blocked_emulated"), environment="physical")])
        self.refused("wrong_check", table, observations=[tampered(observe("wx_exclusive"), check="positive")])

    def test_unknown_and_contradictory_input(self) -> None:
        self.refused("unknown_control", table, not_run=["looks_isolated"])
        self.refused("contradictory_observation", table, observations=[observe("wx_exclusive")],
                     not_run=["wx_exclusive"])
        self.refused("unknown_kind", table, observations=[note()])
        self.refused("unknown_kind", table, runs=[note()])

    def test_every_control_accepted_on_one_board(self) -> None:
        everything: list[Any] = [observe(name, "physical") for name, item in CONTROLS.items()
                                 if not item.get("emulator_only")]
        found = table("physical", observations=everything, acceptance=Accepts())
        self.assertEqual(found["envelope"]["decision"]["outcome"], "PASS")
        # The same evidence says nothing about the next kernel.
        moved = matrix(kernel=digest("9"), machine="ref-synthetic-01", environment="physical",
                       device_profile=found["payload"]["device_profile"], created_at=NOW,
                       observations=everything, runs=[RUNS["physical"]], boards=MEASURED, acceptance=Accepts())
        self.assertEqual(set(states(moved).values()), {"UNKNOWN"})
        self.assertNotEqual(KERNEL, moved["payload"]["kernel"])


class Cases(ContractTest):
    """A control is assessed once every one of its cases has been shown, and not before."""

    def test_every_control_has_cases_and_a_source(self) -> None:
        self.assertEqual(set(CASES), set(CONTROLS))
        for name, entry in CASES.items():
            self.assertTrue(entry["cases"] and entry["sections"], name)
            self.assertEqual(len(entry["cases"]), len(cases_of(name)))
            # What the kernel has no code for, it has no test for either.
            tested = [item for item in entry["cases"] if item["os_test"]]
            self.assertEqual({"absent": 0, "implemented": len(entry["cases"])}.get(
                entry["implementation"], len(tested)), len(tested), name)

    def test_part_of_the_cases_is_unknown(self) -> None:
        everything = sorted(cases_of("wx_exclusive"))
        for missing in everything:
            item = observe("wx_exclusive", cases=[case for case in everything if case != missing])
            found = table(observations=[item], acceptance=Accepts())
            row = next(row for row in found["payload"]["controls"] if row["control"] == "wx_exclusive")
            self.assertEqual((row["state"], row["missing"], row["reasons"]), ("UNKNOWN", [missing], ["cases_missing"]))
        # Several observations may share the work.
        parts = [observe("wx_exclusive", cases=[case]) for case in everything]
        self.assertEqual(states(table(observations=parts))["wx_exclusive"], "DEMONSTRATED")
        self.assertEqual(states(table(observations=parts[1:]))["wx_exclusive"], "UNKNOWN")

    def test_a_violated_case_shows_no_case(self) -> None:
        items = [observe("wx_exclusive", cases=["kernel_tables_walked"], result="VIOLATED")]
        found = table(observations=items)
        self.assertEqual(states(found)["wx_exclusive"], "FAILED")
        row = next(row for row in found["payload"]["controls"] if row["control"] == "wx_exclusive")
        self.assertIn("kernel_tables_walked", row["missing"])

    def test_unknown_cases(self) -> None:
        self.refused("unknown_case", observe, "wx_exclusive", cases=[])
        self.refused("unknown_case", observe, "wx_exclusive", cases=["frames_zeroed"])
        self.refused("wrong_check", table, observations=[tampered(observe("wx_exclusive"), cases=["frames_zeroed"])])

    def test_the_old_format_shows_violations_only(self) -> None:
        found = table(observations=[old(observe("wx_exclusive"))], acceptance=Accepts())
        self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
        self.assertIn("cases_not_stated", reasons(found, "wx_exclusive"))
        self.assertEqual(states(table(observations=[old(observe("wx_exclusive", result="VIOLATED"))]))["wx_exclusive"],
                         "FAILED")


class Specification(ContractTest):
    """A control holds against the text somebody read, at the commit the kernel was built from."""

    def test_nothing_holds_without_the_text(self) -> None:
        for record, reason in ((None, "specification_not_checked"), (specified("CHANGED"), "specification_changed"),
                               (specified("MISSING"), "specification_changed"),
                               (specified(source_commit="b" * 40), "other_source_commit"),
                               (specified(controls=[]), "specification_not_checked")):
            if record and not record["payload"]["controls"]:
                self.refused("schema_violation", table, specified=record)
                continue
            found = table(observations=[observe("wx_exclusive")], specified=record, acceptance=Accepts())
            self.assertEqual(states(found)["wx_exclusive"], "UNKNOWN")
            self.assertEqual(reasons(found, "wx_exclusive"), sorted([reason, "only_a_boot"]))
            bad = table(observations=[observe("wx_exclusive", result="VIOLATED")], specified=record)
            self.assertEqual(states(bad)["wx_exclusive"], "FAILED")
        self.refused("unknown_kind", table, specified=note())

    def test_an_observation_against_another_text(self) -> None:
        item = tampered(observe("wx_exclusive"), specification=digest("9"))
        self.assertIn("other_specification", reasons(table(observations=[item]), "wx_exclusive"))
        moved = specified()
        moved["payload"]["controls"][0]["specification"] = digest("9")
        found = table(observations=[observe(moved["payload"]["controls"][0]["control"])], specified=tampered(moved))
        self.assertIn("specification_changed", reasons(found, moved["payload"]["controls"][0]["control"]))
        self.assertEqual(len({digest_of(name) for name in CASES}), len(CASES))

    def test_a_section(self) -> None:
        text = b"# T\n## A\none\n### A1\ntwo\n```\n## A\n```\n## B\nthree\n"
        self.assertEqual(section(text, "A"), b"## A\none\n### A1\ntwo\n```\n## A\n```\n")
        self.assertEqual(section(text, "A1"), b"### A1\ntwo\n```\n## A\n```\n")
        self.assertEqual(section(text, "B"), b"## B\nthree\n")
        self.assertIsNone(section(text, "C"))
        self.assertIsNone(section(text + b"## A\n", "A"))

    def test_changed_and_missing_text(self) -> None:
        def read(path: str) -> bytes | None:
            return b"## W^X\nEverything is allowed.\n" if path.endswith("0006-memory.md") else None

        found = specification("a" * 40, read, created_at=NOW)
        rows = {row["control"]: row for row in found["payload"]["controls"]}
        self.assertEqual((rows["wx_exclusive"]["state"], rows["wx_exclusive"]["changed"]),
                         ("CHANGED", ["docs/adr/0006-memory.md#W^X"]))
        self.assertEqual(rows["rights_never_grow"]["state"], "MISSING")
        self.assertEqual(found["envelope"]["decision"]["reasons"], ["specification_changed"])


class FromSerial(ContractTest):
    def test_the_kernels_own_tests(self) -> None:
        run = seal(emulator(serial=sha256(LOG)))
        items = from_serial(run, LOG, created_at=NOW)
        self.assertEqual([(item["payload"]["control"], item["payload"]["cases"], item["payload"]["result"])
                          for item in items],
                         [("wx_exclusive", ["kernel_tables_walked"], "HELD"),
                          ("kernel_text_protected", ["write_text_faults"], "VIOLATED"),
                          ("kernel_stack_guarded", ["guard_page_faults", "overflow_reported"], "HELD")])
        found = states(table(runs=[run], observations=items))
        self.assertEqual([found[name] for name in ("wx_exclusive", "kernel_text_protected", "kernel_stack_guarded")],
                         ["UNKNOWN", "FAILED", "DEMONSTRATED"])

    def test_a_test_that_did_both_failed(self) -> None:
        log = b"fzkml-test: ktest.vm.wx-walk pass\nfzkml-test: ktest.vm.wx-walk fail\n"
        items = from_serial(seal(emulator(serial=sha256(log))), log, created_at=NOW)
        self.assertEqual([item["payload"]["result"] for item in items], ["VIOLATED"])

    def test_refusals(self) -> None:
        run = seal(emulator(serial=sha256(LOG)))
        self.refused("serial_mismatch", from_serial, run, LOG + b"\n", created_at=NOW)
        self.refused("unknown_kind", from_serial, note(), LOG, created_at=NOW)
        self.refused("kernel_not_reached", from_serial, seal(stub()), LOG, created_at=NOW)
        # Text that only mentions a test is not a result.
        quiet = b"ktest: run vm.wx-walk\nfzkml-test: ktest.vm.wx-walk passed\n"
        self.assertEqual(from_serial(seal(emulator(serial=sha256(quiet))), quiet, created_at=NOW), [])


if __name__ == "__main__":
    unittest.main()
