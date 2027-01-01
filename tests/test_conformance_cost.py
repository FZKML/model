"""Recorded synthetic costs remain bound to one verification workload."""

from fzkml_common import seal
from support import ACTOR, NOW, ContractTest, copy
from test_conformance import SUITE, proved

from conformance.cost import verification_cost


def record(kind: str, payload: dict) -> dict:
    return seal(kind=kind, subject_id=f"synthetic:{kind}", payload=payload, purpose="synthetic_test",
                actor=ACTOR, policy_epoch=0, created_at=NOW)


class VerificationCost(ContractTest):
    def measure(self, run: dict | None = None, **changes) -> dict:
        options = {
            "system": "mock-verifier-a", "artifact": b"synthetic proof",
            "environment": b"isolated synthetic host", "timing_protocol": b"synthetic wall-time interval",
            "samples_ns": [50, 20, 10, 40, 30], "at": NOW,
        }
        return verification_cost(record("conformance.suite", SUITE), record("conformance.run", run or proved()),
                                 "verify:golden", **(options | changes))

    def test_a_workload_excludes_measurements_and_verifier_build_identity(self) -> None:
        measured = self.measure()
        self.assertEqual((measured["p50_ns"], measured["p95_ns"]), (30, 50))
        self.assertEqual(measured["independent_review"], "NOT_OBTAINED")
        later = proved(revision="r2")
        later["implementation"]["revision"] = "r2"
        distinct = self.measure(later, samples_ns=[25, 30, 35])
        self.assertEqual(distinct["workload"], measured["workload"])
        self.assertNotEqual(distinct["run"], measured["run"])

    def test_different_system_artifact_host_or_protocol_is_not_the_same_workload(self) -> None:
        baseline = self.measure()["workload"]
        for field, value in (("system", "mock-verifier-b"), ("artifact", b"another proof"),
                             ("environment", b"another synthetic host"), ("timing_protocol", b"CPU time")):
            with self.subTest(field=field):
                self.assertNotEqual(self.measure(**{field: value})["workload"], baseline)
        later = copy(proved())
        later["configuration"]["target"] = "another-synthetic-target"
        self.assertNotEqual(self.measure(later)["workload"], baseline)

    def test_bad_evidence_and_unbounded_timings_are_refused(self) -> None:
        self.refused("verification_not_comparable", self.measure, proved(expires_at=NOW))
        self.refused("verification_not_comparable", self.measure, proved(public_inputs=["1"]))
        self.refused("verification_not_comparable", self.measure, proved(result="rejected"))
        for samples in ([], [True], [-1], [1] * 4097):
            self.refused("invalid_timing_samples", self.measure, samples_ns=samples)
        self.refused("invalid_measurement_scope", self.measure, artifact=b"")
