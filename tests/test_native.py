"""Results are compared only when everything that went in is the same (#36)."""

import unittest
from typing import Any

from fzkml_common import Record
from gen.machine import BOARD, MEASURED, emulator, physical, seal, stub, tampered
from gen.native import (CONTRACT, MACHINE, MERGED, REVISION, VERIFIER, Numbers, execute, hosted, native,
                        parity)
from os_assurance.conformance import compare
from support import NOW, ContractTest, digest, note


class Accepts:
    def accepts(self, record: Record) -> bool:
        return True


def released(name: str = "v1") -> dict[str, Any]:
    return {**hosted()["upstream"], "status": "RELEASED", "release": name}


class Runs(ContractTest):
    def test_contradictions_are_refused(self) -> None:
        for body, code in (
            (native(environment="host", machine_evidence=None), "host_only_execution"),
            (hosted(environment="emulator", machine_evidence=digest("1")), "host_only_execution"),
            (native(machine_evidence=None), "machine_evidence_required"),
            (hosted(upstream={**hosted()["upstream"], "repository": "github.com/other/core"}), "wrong_upstream"),
            (hosted(upstream={**hosted()["upstream"], "release": "v1"}), "release_unbound"),
            (hosted(upstream={**released(), "release": None}), "release_unbound"),
            (hosted(outcome="ACCEPTED"), "outcome_mismatch"),
            (hosted(outputs=[]), "outcome_mismatch"),
            (hosted(**{**VERIFIER, "outcome": "REJECTED"}), "outcome_mismatch"),
            (hosted(graph=None), "graph_mismatch"),
            (hosted(operators=[]), "unbound_run"), (hosted(inputs=[]), "unbound_run"),
            (hosted(inputs=hosted()["inputs"] * 2), "conflicting_result"),
            (hosted(outputs=[{"name": "y", "digest": digest(c)} for c in "12"]), "conflicting_result"),
            (hosted(used={"memory_bytes": 4097, "steps": 1}), "limit_exceeded"),
        ):
            self.refused(code, execute, body)


class Parity(ContractTest):
    def outcome(self, a: dict[str, Any], b: dict[str, Any], **options: Any) -> tuple[dict[str, Any], str]:
        found = parity(a, b, **{"acceptance": Accepts(), **options})
        return found["payload"], found["envelope"]["decision"]["outcome"]

    def test_equal(self) -> None:
        found, outcome = self.outcome(hosted(), native())
        self.assertEqual((found["agreement"], outcome), ("EQUAL", "PASS"))
        self.assertEqual(found["gaps"], ["no_board_evidence", "upstream_merged"])
        self.assertEqual(self.outcome(hosted(), native(), acceptance=type("No", (), {
            "accepts": lambda self, record: False})())[1], "NO_DECISION")

    def test_changed_parameters_are_refused(self) -> None:
        x = hosted()["inputs"][0]
        scale = hosted()["quantization"][0]["scale"]
        for change, code in (
            ({"inputs": [{**x, "digest": digest("9")}]}, "input_digest_mismatch"),
            ({"inputs": [{**x, "dtype": "i16"}]}, "input_digest_mismatch"),
            ({"inputs": [{**x, "shape": [4, 1]}]}, "input_digest_mismatch"),
            ({"fixture": {"id": "synthetic-fixture", "digest": digest("9")}}, "fixture_mismatch"),
            ({"artifact": digest("9")}, "artifact_mismatch"), ({"graph": digest("9")}, "graph_mismatch"),
            ({"operators": ["matmul"]}, "operators_changed"),
            ({"quantization": [{"tensor": "x", "scale": {**scale, "zero_point": 1}}]}, "quantization_changed"),
            ({"quantization": [{"tensor": "x", "scale": {**scale, "rounding": "floor"}}]}, "quantization_changed"),
            ({"limits": {"memory_bytes": 8192, "steps": 100}}, "limits_changed"),
            ({"numeric_contract": digest("9")}, "numeric_contract_mismatch"),
            ({"upstream": {**hosted()["upstream"], "revision": "d" * 40}}, "upstream_mismatch"),
        ):
            self.refused(code, parity, hosted(), native(**change))
        self.refused("workload_mismatch", parity, hosted(), native(**VERIFIER, outcome="ACCEPTED"))

    def test_unsupported_operators_and_types(self) -> None:
        odd: dict[str, Any] = {"operators": ["matmul", "softmax"]}
        self.refused("unsupported_operator", parity, hosted(**odd), native(**odd))
        floats: dict[str, Any] = {"inputs": [{**hosted()["inputs"][0], "dtype": "f32"}]}
        self.refused("unsupported_dtype", parity, hosted(**floats), native(**floats))
        # Without a published contract nothing is supported, so nothing is decided.
        found, outcome = self.outcome(hosted(**odd), native(**odd), contract=None)
        self.assertIn("numeric_contract_unavailable", found["gaps"])
        self.assertEqual(outcome, "NO_DECISION")
        self.assertTrue(Numbers().supports(CONTRACT, "matmul"))

    def test_host_run_never_stands_for_native(self) -> None:
        self.refused("host_only_execution", parity, hosted(), hosted())
        self.refused("host_only_execution", parity, native(), native())

    def test_unmerged_upstream(self) -> None:
        self.refused("unmerged_as_merged", parity, hosted(), native(), merged_revisions=frozenset())
        ours: dict[str, Any] = {"upstream": released()}
        self.refused("unmerged_as_released", parity, hosted(**ours), native(**ours))
        self.refused("unmerged_as_released", parity, hosted(**ours), native(**ours), releases={"v1": "d" * 40})
        found, outcome = self.outcome(hosted(**ours), native(**ours), releases={"v1": REVISION})
        self.assertEqual((found["upstream"]["status"], outcome), ("RELEASED", "PASS"))
        for status in ("UNMERGED", "UNKNOWN"):
            ours = {"upstream": {**hosted()["upstream"], "status": status}}
            found, outcome = self.outcome(hosted(**ours), native(**ours))
            self.assertIn(f"upstream_{status.lower()}", found["gaps"])
            self.assertEqual(outcome, "NO_DECISION")
        # One side cannot soften the other's label.
        found, outcome = self.outcome(hosted(**ours), native())
        self.assertEqual(outcome, "NO_DECISION")

    def test_machine_record_must_be_the_one_that_ran(self) -> None:
        for body in (emulator(source_commit="9" * 40), physical(), emulator(target="aarch64-unknown-none")):
            self.refused("machine_mismatch", parity, hosted(), native(), machine=seal(body))
        self.refused("machine_mismatch", parity, hosted(), native(), machine=note())
        test_stub = seal(stub())
        ran = native(machine_evidence=test_stub["envelope"]["digest"])
        self.refused("stub_as_kernel", parity, hosted(), ran, machine=test_stub)
        stopped = seal(emulator(termination="timeout"))
        found, outcome = self.outcome(hosted(), native(machine_evidence=stopped["envelope"]["digest"]),
                                      machine=stopped)
        self.assertIn("machine_run_incomplete", found["gaps"])
        self.assertEqual(outcome, "NO_DECISION")
        silent = {**emulator()["kernel"], "loader": None}
        for body, gap in ((emulator(tests={"passed": 0, "failed": 5}), "machine_tests_failed"),
                          (emulator(milestones=[], kernel=silent, tests={"passed": 0, "failed": 0}),
                           "kernel_not_reached")):
            other = seal(body)
            found, outcome = self.outcome(hosted(), native(machine_evidence=other["envelope"]["digest"]),
                                          machine=other)
            self.assertEqual((gap in found["gaps"], outcome), (True, "NO_DECISION"))

    def test_a_physical_run_needs_a_measured_board(self) -> None:
        def physically(**board: Any) -> tuple[dict[str, Any], str]:
            machine = seal(physical(board={**BOARD, **board}))
            ran = native(environment="physical", machine_evidence=machine["envelope"]["digest"])
            return self.outcome(hosted(), ran, machine=machine, boards=MEASURED)

        self.assertEqual(physically()[1], "PASS")
        for change, gap in (({"machine_id": "never-measured"}, "board_not_measured"),
                            ({"model": "SB-2"}, "wrong_machine"), ({"provenance": None}, "provenance_missing")):
            found, outcome = physically(**change)
            self.assertEqual((gap in found["gaps"], outcome), (True, "NO_DECISION"))

    def test_an_intact_envelope_is_checked_again(self) -> None:
        options: dict[str, Any] = {"machine": MACHINE, "created_at": NOW, "contract": Numbers(),
                                   "merged_revisions": MERGED}
        good = execute(hosted())
        self.refused("host_only_execution", compare, good, tampered(execute(native()), environment="host"),
                     **options)
        bad = tampered(MACHINE, milestones=["kernel_banner", "loader_banner"])
        ran = execute(native(machine_evidence=bad["envelope"]["digest"]))
        self.refused("milestone_out_of_order", compare, good, ran, **{**options, "machine": bad})
        self.refused("unknown_kind", compare, note(), note(), **options)

    def test_first_mismatch_is_named(self) -> None:
        wrong = [{"name": name, "digest": digest("9")} for name in ("layer2", "layer1")]
        found, outcome = self.outcome(hosted(), native(outputs=wrong))
        self.assertEqual((found["agreement"], found["first_mismatch"], outcome),
                         ("DIFFERENT", "output:layer1", "FAIL"))
        extra = [*hosted()["outputs"], {"name": "layer3", "digest": digest("3")}]
        self.assertEqual(self.outcome(hosted(), native(outputs=extra))[0]["first_mismatch"], "output:layer3")

    def test_verifier_reject_code(self) -> None:
        def reject(code: str) -> dict[str, Any]:
            return {**VERIFIER, "outcome": "REJECTED", "code": code}

        self.assertEqual(self.outcome(hosted(**reject("a")), native(**reject("a")))[1], "PASS")
        found, outcome = self.outcome(hosted(**reject("a")), native(**reject("b")))
        self.assertEqual((found["first_mismatch"], outcome), ("code", "FAIL"))
        found, outcome = self.outcome(hosted(**reject("a")), native(**VERIFIER, outcome="ACCEPTED"))
        self.assertEqual((found["first_mismatch"], outcome), ("outcome", "FAIL"))

    def test_exhausted_or_unmeasured_run_decides_nothing(self) -> None:
        for change in ({"outcome": "RESOURCE_EXHAUSTED"}, {"outcome": "ERROR"},
                       {"used": {"memory_bytes": None, "steps": 1}}):
            self.assertEqual(self.outcome(hosted(), native(**change))[1], "NO_DECISION")
        self.assertEqual(self.outcome(hosted(), native(outcome="ERROR"))[0]["agreement"], "NOT_COMPARABLE")

    def test_simd_is_not_called_scalar(self) -> None:
        fast = native(backend={**native()["backend"], "id": "avx2", "kind": "simd"})
        self.assertIn("backend_kind_differs", self.outcome(hosted(), fast)[0]["gaps"])


if __name__ == "__main__":
    unittest.main()
