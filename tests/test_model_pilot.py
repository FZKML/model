"""Fail-closed local pilot preflight and deterministic recorded rehearsals."""

from dataclasses import replace
from unittest.mock import patch

from capacity_support import UNKNOWN, cell, host, layout
from fzkml_common import canonical
from model_manifest import model_candidate
from model_manifest.pilot import preflight, rehearse, run_local
from model_support import ModelWorld
from pilot_support import material_for, recorded
from support import ContractTest, copy, digest
from trust_support import LATER, T0, T1


class PilotPreflight(ContractTest):
    def setUp(self):
        self.world = ModelWorld()
        self.addCleanup(self.world.close)
        self.nomination, self.material, self.metadata = material_for(self.world, "generalist")

    def check(self, material=None, *, nomination=None):
        return preflight(nomination or self.nomination, route="generalist", now=T1, policy_epoch=0, material=material)

    def has(self, gate, status, code, material=None, *, nomination=None):
        result = self.check(material, nomination=nomination)
        self.assertEqual(result["payload"]["checks"][gate], {"status": status, "reason": code})
        self.assertFalse(result["payload"]["authorizes_run"])
        return result

    def test_all_synthetic_gates_pass_as_deterministic_rehearsal_only(self):
        result = self.check(self.material)
        self.assertEqual(result, self.check(self.material))
        self.assertEqual(result["payload"]["status"], "REHEARSAL_ONLY")
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertFalse(result["payload"]["authorizes_run"])
        with patch("socket.socket", side_effect=AssertionError("unexpected network")) as network:
            rehearsed = rehearse(result, counted_by=self.material.expected, count=31, reply=recorded(self.material), now=T1)
            self.refused("local_execution_disabled", run_local)
        network.assert_not_called()
        self.assertEqual(rehearsed, {"status": "REHEARSED", "prompt_tokens": 31, "output_tokens": 7})

    def test_catalogue_only_and_unapproved_host(self):
        self.assertEqual(self.check()["payload"]["status"], "UNASSESSED")
        actual_host = replace(self.material, host=host(synthetic=False))
        self.has("host", "UNASSESSED", "host_review_missing", actual_host)
        self.has("acquisition", "UNASSESSED", "acquisition_review_missing", actual_host)

    def test_incorrect_model_revision(self):
        nomination = model_candidate(canonical({**self.metadata, "sha": "1" * 40}), observed_at=T0)
        self.has("license", "DENIED", "candidate_revision_mismatch", self.material, nomination=nomination)

    def test_missing_and_invalid_licensing(self):
        for license, reason in ((None, "license_unstated"), ("unrelated", "license_mismatch")):
            with self.subTest(license=license):
                nomination = model_candidate(canonical({**self.metadata, "cardData": {"license": license}}), observed_at=T0)
                self.has("license", "UNASSESSED" if license is None else "DENIED", reason, self.material, nomination=nomination)

    def test_candidate_digest_mismatch(self):
        metadata = copy(self.metadata)
        metadata["siblings"][0]["lfs"]["sha256"] = "0" * 64
        self.has("license", "DENIED", "not_the_candidate", self.material,
                 nomination=model_candidate(canonical(metadata), observed_at=T0))

    def test_missing_rights_and_cross_principal_replay(self):
        self.has("rights", "UNASSESSED", "rights_missing", replace(self.material, rights={}))
        self.has("rights", "DENIED", "principal_mismatch", replace(self.material, principal="worker:other"))

    def test_revoked_rights(self):
        decision = next(iter(self.material.rights.values()))
        self.world.store.mark_revoked(decision["envelope"]["digest"])
        self.has("rights", "DENIED", "revoked", self.material)

    def test_runtime_and_dependency_drift(self):
        engine = self.material.engine
        self.has("runtime", "DENIED", "runtime_mismatch", replace(self.material, engine=replace(engine, artifact=digest("9"))))
        self.has("runtime", "UNASSESSED", "dependency_lock_missing",
                 replace(self.material, engine=replace(engine, dependencies=digest("9"))))

    def test_swapped_template_and_tokenizer(self):
        for field in ("tokenizer", "template"):
            with self.subTest(field=field):
                expected = replace(self.material.expected, **{f"{field}_digest": digest("9")})
                self.has("runtime", "DENIED", f"{field}_mismatch", replace(self.material, expected=expected))

    def test_expired_unknown_or_small_host(self):
        self.has("capacity", "DENIED", "host_expired", replace(self.material, host=host(expires_at=T1)))
        self.has("capacity", "UNASSESSED", "capacity_unassessed", replace(self.material, host=host(ram_bytes=UNKNOWN)))
        self.has("capacity", "DENIED", "capacity_exceeded", replace(self.material, host=host(ram_bytes=cell(10))))
        template = self.material.layout["payload"]
        changed = layout(**{**template, "runtime_bytes": {**template["runtime_bytes"], "ram_bytes": UNKNOWN}})
        self.has("capacity", "UNASSESSED", "capacity_unassessed", replace(self.material, layout=changed))

    def test_expired_and_missing_independent_review(self):
        self.has("qualification", "UNASSESSED", "review_missing", replace(self.material, qualification=None))
        evaluation = self.world.dataset("recheck", main=("synthetic independent set",))
        qualification = self.world.qualify(self.material.manifest, evaluation, expires_at=T1)
        self.has("qualification", "DENIED", "qualification_expired", replace(self.material, qualification=qualification))
        qualification = self.world.qualify(self.material.manifest, evaluation, by="same_author")
        self.has("qualification", "DENIED", "reviewer_not_independent", replace(self.material, qualification=qualification))

    def test_unapproved_evaluator_dataset(self):
        evaluation = self.world.dataset("unapproved", main=("synthetic unapproved set",))
        qualification = self.world.qualify(self.material.manifest, evaluation)
        self.has("qualification", "UNASSESSED", "evaluation_missing", replace(self.material, qualification=qualification))

    def test_redacted_identity_usage_and_expired_failures(self):
        result = self.check(self.material)
        reply = recorded(self.material)
        for changes, cause in (
            ({"reply": replace(reply, identity=replace(reply.identity, backend_version="changed"))}, "identity_changed"),
            ({"count": 30}, "recorded_usage_invalid"),
            ({"now": LATER}, "preflight_expired"),
        ):
            with self.subTest(cause=cause):
                failed = rehearse(result, **{"counted_by": self.material.expected, "count": 31, "reply": reply, "now": T1, **changes})
                self.assertEqual(failed, {"status": "REFUSED", "reason": cause})
                self.assertNotIn("secret", canonical(failed).decode())
