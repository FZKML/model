"""Each control needs its own evidence. A boot is evidence for none (#35)."""

import unittest
from typing import Any

from fzkml_common import Record
from gen.isolation import KERNEL, RUNS, observe, table
from gen.machine import BOARD, MEASURED, emulator, physical, seal, stub, tampered
from os_assurance.isolation import BOUNDARIES, CONTROLS, matrix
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


if __name__ == "__main__":
    unittest.main()
