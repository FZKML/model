"""Results are compared only when everything that went in is the same (#36)."""

import unittest
from typing import Any

from fzkml_common import Record
from gen.machine import BOARD, MEASURED, emulator, physical, seal, stub, tampered, told
from gen.native import (BOOTS, CASES, CONTRACT, MACHINE, MERGED, REVISION, ROOT, VERIFIER, Numbers, agreed,
                        answer, case, core, execute, from_core, hosted, native, old, parity, went)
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
            (hosted(**{**VERIFIER, "outcome": "REJECTED", "code": "x", "code_registry": None}),
             "code_without_registry"),
            (native(outcome="ERROR"), "unclassified_error"),
            (native(outcome="UNSUPPORTED", outputs=[]), "unsupported_operation_unnamed"),
            (native(unsupported=["matmul"]), "unsupported_operation_unnamed"),
            (native(outcome="UNSUPPORTED", outputs=[], unsupported=["softmax"]), "unsupported_operation_unnamed"),
            (native(outcome="UNSUPPORTED", unsupported=["matmul"]), "outcome_mismatch"),
            (native(measurement=None), "measurement_method_missing"),
            (native(schema_version="1.2.0"), "unsupported_version"),
        ):
            self.refused(code, execute, body)
        self.refused("outcome_mismatch", execute, old(hosted(outcome="REJECTED", code="x")))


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
            ({"encoding": {"id": "synthetic-encoding", "specification": digest("9")}}, "encoding_mismatch"),
            ({"code_registry": digest("9")}, "code_registry_mismatch"),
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
        self.assertEqual((found["agreement"], outcome), ("NOT_COMPARABLE", "NO_DECISION"))
        silent = {**emulator()["kernel"], "loader": None}
        for body, gap in ((emulator(tests={"passed": 0, "failed": 5}), "machine_tests_failed"),
                          (emulator(milestones=[], kernel=silent, tests={"passed": 0, "failed": 0}),
                           "kernel_not_reached")):
            other = seal(body)
            found, outcome = self.outcome(hosted(), native(machine_evidence=other["envelope"]["digest"]),
                                          machine=other)
            self.assertEqual((gap in found["gaps"], found["agreement"], outcome),
                             (True, "NOT_COMPARABLE", "NO_DECISION"))

    def test_incomplete_machine_cannot_establish_a_numeric_difference(self) -> None:
        for body, reason in ((told(emulator(), expected_failure=True), "negative_test"),
                             (told(emulator(), source_clean=False), "source_not_clean"),
                             (emulator(termination="timeout"), "machine_run_incomplete")):
            machine = seal(body)
            changed = native(machine_evidence=machine["envelope"]["digest"],
                             outputs=[{"name": "layer1", "digest": digest("9")}])
            found, outcome = self.outcome(hosted(), changed, machine=machine)
            self.assertEqual((found["agreement"], found["first_mismatch"], outcome),
                             ("NOT_COMPARABLE", None, "NO_DECISION"))
            self.assertIn(reason, found["gaps"])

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
        for change in ({"outcome": "RESOURCE_EXHAUSTED"}, {"outcome": "ERROR", "code": "crash"},
                       {"used": {"memory_bytes": None, "steps": 1}}):
            self.assertEqual(self.outcome(hosted(), native(**change))[1], "NO_DECISION")
        self.assertEqual(self.outcome(hosted(), native(outcome="ERROR", code="crash"))[0]["agreement"], "NOT_COMPARABLE")

    def test_the_old_format_decides_nothing(self) -> None:
        for a, b in ((old(hosted()), old(native())), (hosted(), old(native())), (old(hosted()), native())):
            found, outcome = self.outcome(a, b)
            self.assertEqual((found["agreement"], outcome), ("EQUAL", "NO_DECISION"))
            self.assertIn("encoding_not_stated", found["gaps"])

    def test_an_operation_one_side_lacks(self) -> None:
        lacks: dict[str, Any] = {"operators": ["matmul", "softmax"], "outcome": "UNSUPPORTED", "outputs": [],
                                 "unsupported": ["softmax"]}
        self.assertEqual(self.outcome(hosted(**lacks), native(**lacks))[1], "PASS")
        both: dict[str, Any] = {**lacks, "operators": ["matmul", "requantize"], "unsupported": ["matmul"]}
        found, outcome = self.outcome(hosted(), native(**both))
        self.assertEqual((found["agreement"], outcome), ("NOT_COMPARABLE", "NO_DECISION"))
        self.assertIn("native_operation_unsupported", found["gaps"])
        self.assertIn("hosted_operation_unsupported", self.outcome(hosted(**both), native())[0]["gaps"])
        found, outcome = self.outcome(hosted(**both), native(**{**both, "unsupported": ["requantize"]}))
        self.assertEqual((found["first_mismatch"], outcome), ("unsupported", "FAIL"))

    def test_two_ways_to_measure(self) -> None:
        other = native(measurement={"memory_bytes": "resident_set", "steps": "operations"})
        found, outcome = self.outcome(hosted(), other)
        self.assertEqual((found["agreement"], outcome), ("EQUAL", "PASS"))
        self.assertIn("resources_measured_differently", found["gaps"])

    def test_simd_is_not_called_scalar(self) -> None:
        fast = native(backend={**native()["backend"], "id": "avx2", "kind": "simd"})
        self.assertIn("backend_kind_differs", self.outcome(hosted(), fast)[0]["gaps"])


class Plans(ContractTest):
    def test_a_plan_has_both_kinds_of_case(self) -> None:
        self.refused("no_negative_case", agreed, cases=CASES[:1])
        self.refused("no_positive_case", agreed, cases=CASES[1:])
        self.refused("duplicate_case", agreed, cases=[*CASES, case("good", mark="1")])
        self.refused("duplicate_case", agreed, cases=[*CASES, case("again")])
        self.refused("contradictory_coverage", agreed, codes_without_case=["bad-shape"])
        self.refused("wrong_upstream", agreed, upstream={"repository": "github.com/other/core", "revision": REVISION})
        for wrong in (case("w", "ACCEPTED", None, "1"), case("w", "COMPUTED", "x", "1"), case("w", "REJECTED", None, "1")):
            self.refused("outcome_mismatch", agreed, cases=[*CASES, wrong])
        self.refused("outcome_mismatch", agreed, code_registry=None)

    def test_from_cores_vectors(self) -> None:
        found = from_core(core())["payload"]
        self.assertEqual([(item["case"], item["outcome"], item["code"]) for item in found["cases"]],
                         [("positive-001", "ACCEPTED", None), ("wrong-key-001", "REJECTED", "wrong-key")])
        # Core's test makes the third vector itself, so its code has no case and the plan says so.
        self.assertEqual(found["codes_without_case"], ["too-large"])
        self.assertEqual(found["limitations"], ["No file for the vector oversized, so it is not a case",
                                                "No case is refused by: The rest"])

    def test_changed_vectors_are_refused(self) -> None:
        good = core()
        for path, data, code in (
            (f"{ROOT}/round.json", b"[]", "fixture_mismatch"), (f"{ROOT}/round.json", None, "fixture_missing"),
            (f"{ROOT}/manifest.json", None, "fixture_missing"), (f"{ROOT}/manifest.json", b"{", "malformed_metadata"),
            (f"{ROOT}/manifest.json", b"{}", "malformed_metadata"),
            ("specs/rejection-codes-v1.json", b'{"codes": []}', "unknown_code"),
            (f"{ROOT}/manifest.json", good[f"{ROOT}/manifest.json"].replace(b'"expected_exit": 3',  # type: ignore[union-attr]
                                                                            b'"expected_exit": 0'), "unknown_code"),
        ):
            self.refused(code, from_core, {**good, path: data})


class Conformance(ContractTest):
    """Every case of the plan is answered for, or named as missing."""

    def state(self, name: str = "good", **changes: Any) -> tuple[str, list[str], str]:
        found = went(**{"acceptance": Accepts(), **changes})
        row = next(row for row in found["payload"]["cases"] if row["case"] == name)
        return row["state"], row["reasons"], found["envelope"]["decision"]["outcome"]

    def with_native(self, *records: Record, name: str = "good", **changes: Any) -> tuple[str, list[str], str]:
        others = [answer(item, boot) for item in CASES if item["case"] != name for boot in BOOTS]
        return self.state(name, native=[*others, *records], **changes)

    def test_everything_reproduced(self) -> None:
        found = went(acceptance=Accepts())
        self.assertEqual({row["state"] for row in found["payload"]["cases"]}, {"EQUAL"})
        self.assertEqual(found["envelope"]["decision"]["outcome"], "PASS")
        # Without someone else's acceptance the same results decide nothing.
        found = went()
        self.assertEqual({row["state"] for row in found["payload"]["cases"]}, {"INCOMPLETE"})
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_nothing_ran(self) -> None:
        found = went(native=[], machines=[], hosted=[])
        self.assertEqual({(row["state"], *row["reasons"]) for row in found["payload"]["cases"]},
                         {("MISSING", "no_hosted_run", "no_native_run")})
        self.assertEqual(self.state(hosted=[])[:2], ("MISSING", ["no_hosted_run"]))

    def test_one_missing_case_stops_a_pass(self) -> None:
        self.assertEqual(self.with_native(name="bad-shape"), ("MISSING", ["no_native_run"], "NO_DECISION"))

    def test_repeats_need_their_own_boot(self) -> None:
        good = CASES[0]
        self.assertEqual(self.with_native(answer(good, BOOTS[0])), ("INCOMPLETE", ["too_few_runs"], "NO_DECISION"))
        same = [answer(good, BOOTS[0]), answer(good, BOOTS[0], used={"memory_bytes": 9, "steps": 9})]
        self.assertEqual(self.with_native(*same)[1], ["too_few_runs"])

    def test_runs_that_disagree(self) -> None:
        wrong = [{"name": "layer1", "digest": digest("9")}, {"name": "layer2", "digest": digest("2")}]
        good = CASES[0]
        self.assertEqual(self.with_native(answer(good, BOOTS[0]), answer(good, BOOTS[1], outputs=wrong)),
                         ("UNSTABLE", ["runs_disagree"], "FAIL"))
        self.assertEqual(self.with_native(*(answer(good, boot, outputs=wrong) for boot in BOOTS)),
                         ("DIFFERENT", ["results_differ"], "FAIL"))

    def test_error_classes_stay_apart(self) -> None:
        bad, good = CASES[1], CASES[0]
        outputs = hosted()["outputs"]
        accepted = answer(bad, BOOTS[0], outcome="COMPUTED", code=None, outputs=outputs)
        self.assertEqual(self.with_native(accepted, answer(bad, BOOTS[1]), name="bad-shape"),
                         ("DIFFERENT", ["accepted_what_must_be_refused"], "FAIL"))
        # That is worth knowing even when nobody ran the reference.
        self.assertEqual(self.with_native(accepted, name="bad-shape", hosted=[])[1], ["accepted_what_must_be_refused"])
        other = [answer(bad, boot, code="other") for boot in BOOTS]
        self.assertEqual(self.with_native(*other, name="bad-shape")[:2], ("DIFFERENT", ["wrong_error_code"]))
        refused = [answer(good, boot, outcome="REJECTED", code="bad-shape", outputs=[]) for boot in BOOTS]
        self.assertEqual(self.with_native(*refused)[:2], ("DIFFERENT", ["refused_what_must_be_accepted"]))
        # A crash on bad input is not a refusal.
        crash = [answer(bad, boot, outcome="ERROR", code="crash") for boot in BOOTS]
        self.assertEqual(self.with_native(*crash, name="bad-shape"),
                         ("UNFINISHED", ["run_did_not_finish"], "NO_DECISION"))
        lacks = [answer(good, boot, outcome="UNSUPPORTED", outputs=[], unsupported=["matmul"]) for boot in BOOTS]
        self.assertEqual(self.with_native(*lacks), ("UNSUPPORTED", ["native_operation_unsupported"], "NO_DECISION"))

    def test_the_reference_has_to_follow_the_plan(self) -> None:
        wrong = answer(CASES[1], code="other")
        self.assertEqual(self.state("bad-shape", hosted=[*(answer(item) for item in CASES), wrong]),
                         ("REFERENCE_WRONG", ["reference_disagrees"], "NO_DECISION"))
        twice = answer(CASES[0], outputs=[{"name": "layer1", "digest": digest("9")}])
        self.assertEqual(self.state(hosted=[*(answer(item) for item in CASES), twice])[0], "REFERENCE_WRONG")

    def test_runs_about_something_else(self) -> None:
        good = CASES[0]
        upstream = {**hosted()["upstream"], "revision": "d" * 40}
        other = {"built": digest("9"), "image": digest("9"), "loader": digest("9")}
        rebuilt, moved = seal(emulator(kernel=other)), seal(physical())
        for record, reason in (
            (answer(good), "host_only_execution"), (execute(old(native())), "encoding_not_stated"),
            (answer(good, BOOTS[0], upstream=upstream), "upstream_mismatch"),
            (answer(good, BOOTS[0], limits={"memory_bytes": 8192, "steps": 100}), "limits_changed"),
            (answer(good, BOOTS[0], encoding={"id": "other", "specification": digest("f")}), "encoding_mismatch"),
            (answer(good, BOOTS[0], code_registry=digest("9")), "code_registry_mismatch"),
            (answer(case("extra", mark="1"), BOOTS[0]), "case_not_in_plan"),
            (answer(good, BOOTS[0], inputs=CASES[1]["inputs"]), "fixture_mismatch"),
            (answer(good, BOOTS[0], fixture={"id": "good", "digest": digest("9")}), "fixture_mismatch"),
            (answer(good, MACHINE), "run_not_supplied"), (answer(good, rebuilt), "other_kernel"),
            (answer(good, moved, environment="physical"), "other_machine"),
            (answer(good, BOOTS[0], backend={"id": "avx2", "kind": "simd", "target": "x86_64-unknown-none"}),
             "other_backend"),
        ):
            found = went(native=[record], machines=[*BOOTS, rebuilt, moved])["payload"]
            self.assertEqual([item["reason"] for item in found["excluded"]], [reason])
            self.assertEqual({row["state"] for row in found["cases"]}, {"MISSING"})
        self.refused("host_only_execution", went, environment="host")
        self.refused("unknown_kind", went, native=[note()])
        self.refused("unknown_kind", went, machines=[note()])
        self.refused("unknown_kind", went, agreed=note())
        self.refused("no_negative_case", went, agreed=tampered(agreed(), cases=CASES[:1]))


if __name__ == "__main__":
    unittest.main()
