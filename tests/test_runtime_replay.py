"""Rehearse lifecycle boundaries with inert recorded replies only."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from model_manifest.build_profile import RuntimePin
from model_manifest.pilot import Custody, preflight
from model_manifest.runtime_replay import End, Frame, Recording, Target, Workload, compatibility, run_recording
from model_support import ModelWorld
from pilot_support import material_for
from support import ContractTest, digest
from trust_support import LATER, T1


def workload_for(expected, *, warm=False, cancel=False):
    request = digest("a")
    workload = Workload(request, 8, 200, 30, warm=warm, cancel_after_chunks=1 if cancel else None)
    chunks = (Frame(expected, 9, request, 2, "synthetic_private_chunk"),)
    if not cancel:
        chunks += (Frame(expected, 12, request, 3),)
    script = Recording(
        Frame(expected, 10), Frame(expected, 6, request, 31), chunks,
        End(Frame(expected, 8, request), "cancelled" if cancel else "stop", 31, 2 if cancel else 5, 10),
        Frame(expected, 5), Frame(expected, 7, request) if warm else None,
    )
    return workload, script


class RuntimeReplay(ContractTest):
    def setUp(self):
        self.world = ModelWorld()
        self.addCleanup(self.world.close)
        self.nomination, material, _ = material_for(self.world, "generalist")
        self.engine = replace(material.engine, backend="vllm")
        self.expected = replace(material.expected, backend="vllm")
        self.material = replace(material, engine=self.engine, expected=self.expected)
        self.assessment = preflight(self.nomination, route="generalist", now=T1, policy_epoch=0, material=self.material)
        self.workload, self.script = workload_for(self.expected)
        self.target = Target("safetensors", "linux", "cuda")

    def run_script(self, **options):
        return run_recording(**{
            "assessment": self.assessment, "engine": self.engine, "target": self.target,
            "recording": self.script, "workload": self.workload, "now": T1, "policy_epoch": 0, **options,
        })

    def test_cold_warm_and_stream_are_deterministic_without_a_transport(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")) as network:
            cold = self.run_script()
            self.assertEqual(cold, self.run_script())
            warm, script = workload_for(self.expected, warm=True)
            result = self.run_script(recording=script, workload=warm)
        network.assert_not_called()
        self.assertEqual(cold["status"], "REHEARSED")
        self.assertEqual((cold["prompt_tokens"], cold["output_tokens"], cold["cost_micros"]), (31, 5, 10))
        self.assertEqual(cold["durations_ms"]["stream"], 21)
        self.assertEqual(result["durations_ms"]["warmup"], 7)
        self.assertTrue(result["teardown_verified"])
        self.assertFalse(result["authorizes_run"])
        self.assertNotIn("synthetic_private_chunk", repr(result))

    def test_cancel_needs_an_ack_and_never_accepts_an_extra_chunk(self):
        cancelled, script = workload_for(self.expected, warm=True, cancel=True)
        result = self.run_script(recording=script, workload=cancelled)
        self.assertEqual((result["status"], result["output_tokens"]), ("CANCELLED", 2))
        self.assertTrue(result["teardown_verified"])
        late = replace(script, chunks=(*script.chunks, *script.chunks))
        self.assertEqual(self.run_script(recording=late, workload=cancelled)["reason"], "continued_after_cancel")
        uncertain = replace(script, end=replace(script.end, reason="stop"))
        self.assertEqual(self.run_script(recording=uncertain, workload=cancelled)["reason"], "cancellation_unconfirmed")

    def test_timeout_and_bad_streaming_usage_are_separate_from_teardown(self):
        timed = self.run_script(workload=replace(self.workload, deadline_ms=17))
        self.assertEqual(timed["reason"], "recorded_timeout")
        self.assertTrue(timed["teardown_verified"])
        teardown = self.run_script(workload=replace(self.workload, teardown_limit_ms=4))
        self.assertEqual(teardown["reason"], "teardown_timeout")
        self.assertFalse(teardown["teardown_verified"])
        for reason, changes in (
            ("recorded_usage_invalid", {"recording": replace(self.script, end=replace(self.script.end, input_tokens=99))}),
            ("context_exceeded", {"workload": replace(self.workload, output_limit=2048)}),
            ("output_limit_exceeded", {"workload": replace(self.workload, output_limit=3)}),
            ("budget_exceeded", {"workload": replace(self.workload, cost_limit_micros=9)}),
            ("budget_unassessed", {"workload": replace(self.workload, cost_limit_micros=None)}),
            ("cost_unassessed", {"recording": replace(self.script, end=replace(self.script.end, cost_micros=None))}),
            ("warmup_mismatch", {"workload": replace(self.workload, warm=True)}),
        ):
            with self.subTest(reason=reason):
                result = self.run_script(**changes)
                self.assertEqual((result["status"], result["reason"]), ("REFUSED", reason))

    def test_exact_identity_and_request_survive_all_provider_boundaries(self):
        for changed in (
            replace(self.script.count, identity=replace(self.expected, tokenizer_digest=digest("b"))),
            replace(self.script.count, request=digest("c")),
            replace(self.script.count, identity=replace(self.expected, template_digest=digest("c"))),
        ):
            result = self.run_script(recording=replace(self.script, count=changed))
            self.assertEqual(result["reason"], "identity_or_request_changed")
        changed = replace(self.script, end=replace(self.script.end, frame=replace(self.script.end.frame, request=digest("d"))))
        self.assertEqual(self.run_script(recording=changed)["reason"], "identity_or_request_changed")
        altered = replace(self.script, teardown=replace(self.script.teardown, identity=replace(self.expected, build_digest=digest("e"))))
        self.assertFalse(self.run_script(recording=altered)["teardown_verified"])
        self.assertEqual(self.run_script(engine=replace(self.engine, dependencies=digest("f")))["reason"], "engine_lock_changed")

    def test_preflight_is_current_and_targets_stay_distinct(self):
        self.assertEqual(self.run_script(now=LATER)["reason"], "preflight_expired")
        self.assertEqual(self.run_script(policy_epoch=1)["reason"], "stale_policy_epoch")
        self.assertEqual(self.run_script(target=Target("gguf", "linux", "cuda"))["reason"], "runtime_format_mismatch")
        self.assertEqual(self.run_script(target=Target("safetensors", "macos", "metal"))["reason"], "runtime_hardware_mismatch")
        self.assertEqual(compatibility("onnx_runtime", Target("onnx", "linux", "cpu")), "manifest_format_unavailable")
        for family, target in (("llama_cpp", Target("gguf", "macos", "metal")),
                               ("pytorch", Target("safetensors", "linux", "cpu")),
                               ("rust_native", Target("gguf", "linux", "cpu"))):
            self.assertEqual(compatibility(family, target), "recorded_profile_supported")

    def test_recorded_work_ends_strictly_before_preflight_expiry(self):
        engine = replace(self.engine, budget=replace(self.engine.budget, max_wall_ms=1500))
        material = replace(self.material, engine=engine, expires_at="2030-01-01T00:01:01Z")
        assessment = preflight(self.nomination, route="generalist", now=T1, policy_epoch=0, material=material)
        workload = replace(self.workload, deadline_ms=1400)

        for finish_ms, status, reason in (
            (962, "REHEARSED", "recorded_completion"),
            (963, "REFUSED", "preflight_expired"),
        ):
            with self.subTest(finish_ms=finish_ms):
                end = replace(self.script.end, frame=replace(self.script.end.frame, elapsed_ms=finish_ms))
                result = self.run_script(
                    engine=engine, assessment=assessment, workload=workload,
                    recording=replace(self.script, end=end),
                )
                self.assertEqual((result["status"], result["reason"]), (status, reason))
                self.assertTrue(result["teardown_verified"])

    def test_explicit_custody_cannot_fall_back_to_synthetic_evidence(self):
        def check(intake):
            material = replace(self.material, custody=Custody(intake, {}))
            return preflight(self.nomination, route="generalist", now=T1, policy_epoch=0, material=material)["payload"]

        engine = self.material.verifier.engine
        intake = SimpleNamespace(store=engine.store, ledger=engine.ledger)
        report = check(intake)
        self.assertEqual(report["status"], "UNASSESSED")
        self.assertEqual(report["checks"]["acquisition"]["reason"], "acquisition_review_missing")
        report = check(SimpleNamespace(store=object(), ledger=engine.ledger))
        self.assertEqual(report["status"], "DENIED")
        self.assertEqual(report["checks"]["acquisition"]["reason"], "different_store")

    def test_preflight_and_workload_cannot_widen_rehearsal_budget(self):
        cleared = replace(self.material, engine=replace(self.engine, budget=None))
        missing = preflight(self.nomination, route="generalist", now=T1, policy_epoch=0, material=cleared)["payload"]
        self.assertEqual(missing["checks"]["budget"], {"status": "UNASSESSED", "reason": "budget_unassessed"})
        self.assertEqual(missing["status"], "UNASSESSED")
        self.assertEqual(missing["schema_version"], "1.1.0")
        caps = self.engine.budget
        invalid = replace(self.material, engine=replace(self.engine, budget=replace(caps, max_cost_micros=True)))
        check = preflight(self.nomination, route="generalist", now=T1, policy_epoch=0, material=invalid)["payload"]
        self.assertEqual(check["checks"]["budget"], {"status": "DENIED", "reason": "invalid_budget"})
        for options, reason in (
            ({"cost_limit_micros": 31}, "budget_exceeded"),
            ({"deadline_ms": 201}, "deadline_limit_exceeded"),
            ({"output_limit": 2049}, "output_limit_exceeded"),
        ):
            with self.subTest(reason=reason):
                reply = self.run_script(workload=replace(self.workload, **options))
                self.assertEqual((reply["status"], reply["reason"], reply["teardown_verified"]), ("REFUSED", reason, False))
        changed = replace(self.engine, budget=replace(caps, max_cost_micros=31))
        self.assertEqual(self.run_script(engine=changed)["reason"], "engine_lock_changed")
        tight = replace(self.engine, budget=replace(caps, max_wall_ms=49))
        assessment = preflight(self.nomination, route="generalist", now=T1, policy_epoch=0,
                               material=replace(self.material, engine=tight))
        result = self.run_script(assessment=assessment, engine=tight, workload=replace(self.workload, deadline_ms=49))
        self.assertEqual((result["reason"], result["teardown_verified"]), ("deadline_limit_exceeded", True))

    def test_build_profile_pin_cannot_replace_the_engine_lock(self):
        pin = RuntimePin("vllm", self.engine.revision, digest("a"), "linux", "cuda", 1024, 1024)
        material = replace(self.material, runtime_pin=pin)
        result = preflight(self.nomination, route="generalist", now=T1, policy_epoch=0, material=material)["payload"]
        self.assertEqual(result["checks"]["runtime"], {"status": "DENIED", "reason": "runtime_mismatch"})
