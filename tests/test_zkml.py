"""Exact synthetic arithmetic and fail-closed zkML receipt replay."""

import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from fzkml_common import ContractError, canonical, load, seal, sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from conformance.zkml.evidence import CostRecording, ReceiptPin, assess, proof_cost
from conformance.zkml.reference import quantize
from conformance.zkml.relations import evaluate, public_inputs, seal_relation
from conformance.zkml.synthetic import ARTIFACT, AT, CASES, EPOCH, EXPIRES, fixture, recorded_run, replay


def reseal(record, **changes):
    envelope = record["envelope"]
    fields = {
        "kind": envelope["kind"], "subject_id": envelope["subject"]["id"], "payload": record["payload"],
        "purpose": envelope["purpose"], "actor": envelope["actor"], "policy_epoch": envelope["policy_epoch"],
        "created_at": envelope["created_at"], "inputs": envelope["inputs"],
    }
    return seal(**(fields | changes))


class ZkmlArithmeticTests(unittest.TestCase):
    def test_all_24_relation_variants_and_replay_are_deterministic(self):
        for operation, variants in CASES.items():
            for index in range(len(variants)):
                with self.subTest(operation=operation, index=index):
                    relation, witness = fixture(operation, index)
                    self.assertEqual(evaluate(load(canonical(relation)), witness), variants[index][2])
        first = replay()
        self.assertEqual(canonical(replay()), canonical(first))
        self.assertEqual(len(first["variants"]), 24)
        self.assertEqual(first["disagreements"], 0)

    def test_signed_ties_and_exact_quantization_error(self):
        for numerator in range(-19, 20, 2):
            with self.subTest(numerator=numerator):
                real = Fraction(numerator, 8)
                encoded, error = quantize(numerator, 8, scale=4, bound=32)
                self.assertEqual(encoded, round(real * 4))
                self.assertEqual(error, abs(real - Fraction(encoded, 4)))

    def test_invalid_rational_and_out_of_bound_encoding(self):
        for numerator, denominator, scale, bound, error in (
            (True, 8, 4, 32, "invalid_quantization"),
            (3, 0, 4, 32, "invalid_quantization"),
            (3, -8, 4, 32, "invalid_quantization"),
            (3, 8, 0, 32, "invalid_quantization"),
            (3, 8, 4, 0, "invalid_quantization"),
            (65, 8, 4, 31, "quantization_overflow"),
        ):
            with self.subTest(numerator=numerator, denominator=denominator, scale=scale, bound=bound):
                with self.assertRaisesRegex(ContractError, error):
                    quantize(numerator, denominator, scale=scale, bound=bound)

    def test_relation_shape_operation_scope_and_m5_source_lock(self):
        relation, _ = fixture("m5_inference", 0)
        ref = relation["payload"]
        for edits, error in (
            ({"operation": "transformer"}, "schema_violation"),
            ({"output_shape": [2]}, "relation_shape_mismatch"),
            ({"witness_shapes": {"features": [4], "weights": [1]}}, "relation_shape_mismatch"),
            ({"public_input_layout": list(reversed(ref["public_input_layout"]))}, "wrong_public_input_layout"),
            ({"claim": "named_bounded_arithmetic"}, "unsupported_relation_claim"),
            ({"numeric": ref["numeric"] | {"scale": 2}}, "incompatible_numeric_contract"),
            ({"core_revision": "a" * 40}, "unrecognized_core_workload"),
            ({"core_sources": ref["core_sources"][1:]}, "unrecognized_core_workload"),
            ({"core_sources": ref["core_sources"] * 2}, "duplicate_source_path"),
            ({"private_weights": [1, 1, -2, 1]}, "unknown_field"),
        ):
            with self.subTest(edits=edits), self.assertRaisesRegex(ContractError, error):
                seal_relation(ref | edits, subject_id="synthetic:invalid", policy_epoch=EPOCH, at=AT)

    def test_overflow_is_checked_at_each_arithmetic_boundary(self):
        for operation, index, limits, witness, error in (
            ("quantized_linear", 2, {"product_bound": 5}, None, "product_overflow"),
            ("quantized_linear", 5, {"accumulator_bound": 8}, None, "accumulator_overflow"),
            ("bounded_sum", 2, {"accumulator_bound": 40}, {"values": [32, 32]}, "accumulator_overflow"),
            ("tensor_add", 3, {"output_bound": 64}, {"left": [32, -32], "right": [32, -32]}, None),
            ("bounded_sum", 0, {"output_bound": 1}, {"values": [2]}, "output_overflow"),
        ):
            with self.subTest(operation=operation, limits=limits):
                relation, default = fixture(operation, index)
                payload = relation["payload"]
                constrained = seal_relation(payload | {"numeric": payload["numeric"] | limits},
                                            subject_id="synthetic:constrained", policy_epoch=EPOCH, at=AT)
                if error is None:
                    self.assertEqual(evaluate(constrained, witness or default), [64, -64])
                else:
                    with self.assertRaisesRegex(ContractError, error):
                        evaluate(constrained, witness or default)

    def test_intermediate_overflow_cannot_be_hidden_by_later_cancellation(self):
        relation, _ = fixture("bounded_sum", 2)
        payload = relation["payload"]
        narrowed = seal_relation(
            payload | {"dimensions": [3], "witness_shapes": {"values": [3]}, "outputs": [32],
                       "numeric": payload["numeric"] | {"accumulator_bound": 32}},
            subject_id="synthetic:narrowed", policy_epoch=EPOCH, at=AT,
        )
        with self.assertRaisesRegex(ContractError, "accumulator_overflow"):
            evaluate(narrowed, {"values": [32, 32, -32]})
        self.assertEqual(evaluate(narrowed, {"values": [32, -32, 32]}), [32])

    def test_invalid_witness_is_never_serialized(self):
        relation, _ = fixture("bounded_sum", 1)
        for witness, error in (
            ({"values": [32]}, "witness_shape_mismatch"),
            ({"values": [1, 2], "extra": [3]}, "witness_shape_mismatch"),
            ({"values": [True, 1]}, "invalid_witness_value"),
            ({"values": [33, 1]}, "invalid_witness_value"),
        ):
            with self.subTest(witness=witness), self.assertRaisesRegex(ContractError, error):
                evaluate(relation, witness)

    def test_arithmetic_disagrees_independently_of_matching_receipt(self):
        relation, _ = fixture("bounded_sum", 1)
        run = recorded_run(relation)
        pin = ReceiptPin(relation["envelope"]["digest"], run["envelope"]["digest"], sha256(ARTIFACT), EPOCH)
        wrong = assess(relation, witness={"values": [0, 0]}, run=run, pin=pin, at=AT, epoch=EPOCH)
        self.assertEqual(wrong["payload"]["arithmetic"], "disagrees")
        self.assertEqual(wrong["payload"]["recorded_verification"], "matches_fixture")
        self.assertEqual(wrong["envelope"]["decision"]["outcome"], "FAIL")


class ZkmlReceiptTests(unittest.TestCase):
    def setUp(self):
        self.relation, self.witness = fixture("m5_inference", 0)
        self.run = recorded_run(self.relation)
        self.pin = self.pin_run(self.run)

    def pin_run(self, run):
        return ReceiptPin(self.relation["envelope"]["digest"], run["envelope"]["digest"], sha256(ARTIFACT), EPOCH)

    def test_matching_record_stays_no_decision(self):
        result = assess(self.relation, witness=self.witness, run=self.run, pin=self.pin, epoch=EPOCH, at=AT)
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(result["payload"]["arithmetic"], "matches_fixture")
        self.assertEqual(result["payload"]["recorded_verification"], "matches_fixture")
        for axis in ("proof_validity", "model_quality", "implementation_correctness", "privacy"):
            self.assertEqual(result["payload"][axis], "NOT_ASSESSED")
        self.assertEqual(result["payload"]["independent_review"], "NOT_OBTAINED")

    def test_no_receipt_means_no_proof_evidence(self):
        result = assess(self.relation, witness=self.witness, epoch=EPOCH, at=AT)
        self.assertEqual(result["payload"]["recorded_verification"], "not_run")
        with self.assertRaisesRegex(ContractError, "receipt_pin_required"):
            assess(self.relation, run=self.run, epoch=EPOCH, at=AT)

    def test_wrong_statement_commitment_output_and_order_disagree(self):
        correct = public_inputs(self.relation)
        for index in (0, 32, 64):
            changed = correct.copy()
            changed[index] = str(int(changed[index]) + 1)
            run = recorded_run(self.relation, statement=changed)
            with self.subTest(index=index):
                result = assess(self.relation, run=run, pin=self.pin_run(run), epoch=EPOCH, at=AT)
                self.assertEqual(result["payload"]["recorded_verification"], "disagrees")
                self.assertEqual(result["envelope"]["decision"]["outcome"], "FAIL")
        run = recorded_run(self.relation, statement=correct[::-1])
        result = assess(self.relation, run=run, pin=self.pin_run(run), epoch=EPOCH, at=AT)
        self.assertEqual(result["payload"]["recorded_verification"], "disagrees")
        run = recorded_run(self.relation, result="rejected")
        self.assertEqual(assess(self.relation, run=run, pin=self.pin_run(run), epoch=EPOCH, at=AT)
                         ["payload"]["recorded_verification"], "disagrees")

    def test_stale_round_model_revision_and_policy_are_refused(self):
        payload = self.relation["payload"]
        for changes in ({"round_id": "synthetic:round-2"}, {"model": payload["model"] | {"revision": "2"}}):
            revised = seal_relation(payload | changes, subject_id="synthetic:revised", policy_epoch=EPOCH, at=AT)
            with self.subTest(changes=changes), self.assertRaisesRegex(ContractError, "unrecognized_receipt"):
                assess(revised, run=self.run, pin=self.pin, epoch=EPOCH, at=AT)
        with self.assertRaisesRegex(ContractError, "stale_policy_epoch"):
            assess(self.relation, run=self.run, pin=self.pin, epoch=EPOCH + 1, at=AT)
        with self.assertRaisesRegex(ContractError, "expired_verification_key"):
            assess(self.relation, run=self.run, pin=self.pin, epoch=EPOCH, at=EXPIRES)

    def test_tampered_run_wrong_purpose_and_unpinned_artifact(self):
        tampered = deepcopy(self.run)
        tampered["payload"]["receipts"][0]["result"] = "rejected"
        with self.assertRaisesRegex(ContractError, "digest_mismatch"):
            assess(self.relation, run=tampered, pin=self.pin, epoch=EPOCH, at=AT)
        wrong = reseal(self.run, purpose="evidence")
        with self.assertRaisesRegex(ContractError, "wrong_receipt_scope"):
            assess(self.relation, run=wrong, pin=self.pin_run(wrong), epoch=EPOCH, at=AT)
        with self.assertRaisesRegex(ContractError, "unrecognized_receipt"):
            assess(self.relation, run=self.run, pin=replace(self.pin, run=sha256(b"unknown")),
                   epoch=EPOCH, at=AT)
        with self.assertRaisesRegex(ContractError, "artifact_identity_mismatch"):
            assess(self.relation, run=self.run, pin=replace(self.pin, artifact=sha256(b"other")),
                   epoch=EPOCH, at=AT)

    def test_wrong_key_verifier_receipt_expiry_and_suite_fail_closed(self):
        payload = self.run["payload"]
        [receipt] = payload["receipts"]
        for changes, error in (
            ({"key": sha256(b"superseded key")}, "stale_relation_or_key"),
            ({"receipts": [receipt | {"key": sha256(b"superseded receipt key")}]}, "stale_receipt"),
            ({"receipts": [receipt | {"verifier": "synthetic:unapproved"}]}, "wrong_verifier"),
            ({"receipts": [receipt | {"expires_at": AT}]}, "expired_or_unbounded_receipt"),
            ({"receipts": [receipt | {"expires_at": None}]}, "expired_or_unbounded_receipt"),
            ({"receipts": [receipt | {"expires_at": "2026-03-01T00:00:00Z"}]}, "expired_or_unbounded_receipt"),
            ({"suite": sha256(b"wrong suite")}, "incompatible_statement_contract"),
        ):
            run = reseal(self.run, payload=payload | changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ContractError, error):
                assess(self.relation, run=run, pin=self.pin_run(run), epoch=EPOCH, at=AT)

    def test_cost_plan_has_unknown_metrics_and_scripted_cost_has_exact_scope(self):
        plan = proof_cost(self.relation, epoch=EPOCH, at=AT)["payload"]
        self.assertIsNone(plan["workload"])
        self.assertIsNone(plan["metrics"]["proof_bytes"])
        self.assertIsNone(plan["metrics"]["plain_inference_ns"])
        recording = CostRecording(
            ARTIFACT, b"fixture environment", b"fixture timing protocol", [40, 10, 30, 20],
            constraint_count=32, setup_ns=400, prover_ns=80, plain_inference_ns=5, peak_bytes=16_384,
            max_quantization_error=Fraction(1, 8),
        )
        params = {"run": self.run, "pin": self.pin, "epoch": EPOCH, "at": AT}
        cost = proof_cost(self.relation, recording=recording, **params)["payload"]
        self.assertEqual(cost["mode"], "synthetic_recording")
        self.assertEqual(cost["metrics"]["proof_bytes"], len(ARTIFACT))
        self.assertEqual(cost["metrics"]["verifier_p50_ns"], 20)
        self.assertEqual(cost["metrics"]["verifier_p95_ns"], 40)
        self.assertEqual(cost["metrics"]["max_quantization_error"], {"numerator": 1, "denominator": 8})
        other = proof_cost(self.relation, recording=replace(recording, environment=b"different"), **params)
        self.assertNotEqual(other["payload"]["workload"], cost["workload"])
        for bad, error in (
            (replace(recording, artifact=b"wrong bytes"), "artifact_identity_mismatch"),
            (replace(recording, verifier_samples_ns=[0]), "invalid_timing_samples"),
            (replace(recording, max_quantization_error=Fraction(-1, 8)), "invalid_quantization_error"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ContractError, error):
                proof_cost(self.relation, recording=bad, **params)
        rejected = recorded_run(self.relation, result="rejected")
        with self.assertRaisesRegex(ContractError, "verification_not_comparable"):
            proof_cost(self.relation, recording=recording, run=rejected, pin=self.pin_run(rejected), epoch=EPOCH, at=AT)
