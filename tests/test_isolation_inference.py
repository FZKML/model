"""Synthetic records exercise the offline native-inference evidence judge."""

import json
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fzkml_common import sha256
from test_isolation_qualification import NOW, digest, invented, qualify

FOLDER = Path(__file__).resolve().parents[1] / "docs/infra/isolation"
with patch.object(sys, "path", [str(FOLDER), *sys.path]):
    INFERENCE = runpy.run_path(str(FOLDER / "inference.py"))


def recorded(candidate="kvm_microvm_bare_metal", mode="cpu"):
    isolation = invented(candidate)
    source = json.dumps(isolation).encode()
    stage = isolation["stages"]["hostile"]
    packet = INFERENCE["template"]()
    kernel = stage["components"]["kernel"]
    packet.update(isolation_packet=sha256(source), synthetic=True, machine=stage["machine"],
                  observed_at="2030-01-30T06:00:00Z", reviewed_at="2030-01-30T12:00:00Z",
                  execution=qualify.CANDIDATES[candidate], device_mode=mode)
    packet["host"].update(platform="linux", architecture="x86_64", memory="separate", cpu_features=digest(35),
                          firmware=digest(36))
    packet["runtime"].update(image=digest(25), dependencies=digest(26), host_kernel=kernel, execution_kernel=kernel,
                             backend="cpu")
    packet["workload"].update(build=digest(30), inputs=digest(31), context_tokens=2048, sequences=2, batch_tokens=1024)
    packet["limits"].update(ram_bytes=1000, ram_reserve_bytes=400, accelerator_bytes=0, accelerator_reserve_bytes=0,
                            cold_ms=1000, warm_ms=100, buffer_bytes=60)
    packet["samples"].update(cold_ms=[900] * 30, warm_ms=[90] * 30, ram_peak_bytes=[600] * 30,
                             accelerator_peak_bytes=[0] * 30, observed_devices=[mode] * 30, failed=0,
                             buffer_peak_bytes=[60] * 30, warm_output_tokens=[9] * 30)
    packet["checks"].update(native_inference=True, runtime_compatible=True)
    judge = isolation["people"]["judge"]
    packet["review"].update(id=judge["id"], controller=judge["controller"], raw_log_digest=digest(32),
                            reviewed_log_digest=digest(32))
    if mode == "gpu":
        packet["runtime"].update(driver=digest(27), accelerator=digest(28), backend="cuda")
        packet["samples"]["accelerator_peak_bytes"] = [500] * 30
        packet["limits"].update(accelerator_bytes=700, accelerator_reserve_bytes=200)
        packet["checks"]["reviewed_dedicated_accelerator"] = True
    return packet, source


class InferenceQualification(unittest.TestCase):
    def assess(self, packet, source, now=NOW):
        return INFERENCE["assess"](packet, source, now)

    def test_two_linux_profiles_record_rehearsal_only(self):
        for candidate, mode in (("physical_machine_reimaged", "gpu"), ("physical_machine_reimaged", "cpu"),
                                ("kvm_microvm_bare_metal", "cpu"), ("guest_on_separate_mac", "cpu")):
            with self.subTest(candidate=candidate, mode=mode):
                inputs = recorded(candidate, mode)
                report = self.assess(*inputs)
                self.assertEqual(report, self.assess(*inputs))
                self.assertEqual(report["status"], "REHEARSAL_ONLY")
                self.assertFalse(report["authorizes_run"])
                self.assertEqual(report["metrics"]["ram_peak_bytes"], 600)
                self.assertEqual(report["metrics"]["warm_p50_output_tokens_per_second"], 100)

    def test_unified_pool_has_one_physical_limit_at_same_sample(self):
        packet, source = recorded("physical_machine_reimaged", "gpu")
        packet["host"].update(platform="macos", architecture="aarch64", memory="unified")
        packet["runtime"]["backend"] = "metal"
        packet["limits"].update(ram_bytes=1200, ram_reserve_bytes=400)
        packet["samples"].update(ram_peak_bytes=[600, 300] * 15, accelerator_peak_bytes=[200, 500] * 15)
        report = self.assess(packet, source)
        self.assertEqual((report["status"], report["metrics"]["unified_peak_bytes"]), ("REHEARSAL_ONLY", 800))
        packet["samples"]["ram_peak_bytes"][1] = 301
        self.assertIn("unified_exhausted", self.assess(packet, source)["failures"])
        packet["host"]["platform"] = "linux"
        self.assertIn("runtime_backend_mismatch", self.assess(packet, source)["failures"])

    def test_unmeasured_and_mislabeled_packets_never_pass(self):
        packet, source = recorded()
        report = self.assess(INFERENCE["template"](), source)
        self.assertEqual(report["status"], "NO_DECISION")
        self.assertIn("runtime_identity", report["missing"])
        packet["synthetic"] = False
        self.assertEqual(self.assess(packet, source)["status"], "REHEARSAL_ONLY")
        self.assertIn("isolation_packet_mismatch", self.assess(packet, source + b"\n")["missing"])
        self.assertEqual(self.assess(packet, source, "2030-06-01T00:00:00Z")["status"], "NO_DECISION")

    def test_identity_conflict_or_missing_independence_stays_unassessed(self):
        for group, key, value, reason in (
            ("runtime", "host_kernel", digest(500), "kernel_mismatch"),
            ("review", "controller", "synthetic-org-a", "independent_reviewer"),
            ("review", "reviewed_log_digest", digest(500), "reviewed_measurement_log"),
            ("workload", "batch_tokens", None, "workload_cell"),
            ("samples", "ram_peak_bytes", [600] * 29, "samples_ram_peak_bytes"),
        ):
            with self.subTest(reason=reason):
                packet, source = recorded()
                packet[group][key] = value
                self.assertEqual(self.assess(packet, source)["status"], "NO_DECISION")
                self.assertIn(reason, self.assess(packet, source)["missing"])

    def test_resource_exhaustion_and_no_cpu_fallback(self):
        for group, key, value, reason in (
            ("samples", "observed_devices", ["gpu"] * 29 + ["cpu"], "unexpected_execution_device"),
            ("samples", "accelerator_peak_bytes", [500] * 29 + [501], "accelerator_exhausted"),
            ("samples", "ram_peak_bytes", [600] * 29 + [601], "ram_exhausted"),
            ("samples", "warm_ms", [90] * 28 + [101] * 2, "limit_warm_ms"),
            ("samples", "buffer_peak_bytes", [60] * 29 + [61], "buffer_exhausted"),
            ("checks", "runtime_compatible", False, "runtime_compatibility"),
            ("checks", "reviewed_dedicated_accelerator", False, "dedicated_accelerator"),
        ):
            with self.subTest(reason=reason):
                packet, source = recorded("physical_machine_reimaged", "gpu")
                packet[group][key] = value
                self.assertEqual(self.assess(packet, source)["status"], "DISQUALIFIED")
                self.assertIn(reason, self.assess(packet, source)["failures"])
        for candidate in ("guest_on_separate_mac", "kvm_microvm_bare_metal"):
            self.assertIn("accelerator_boundary_unsupported", self.assess(*recorded(candidate, "gpu"))["failures"])

    def test_review_eligibility_does_not_authorize_a_real_run(self):
        packet, source = recorded()
        base = json.loads(source)
        base["people"]["measurer"].update(id="operator:a", controller="owner-a")
        base["people"]["judge"].update(id="reviewer:b", controller="owner-b")
        source = json.dumps(base).encode()
        packet.update(synthetic=False, isolation_packet=sha256(source))
        packet["review"].update(id="reviewer:b", controller="owner-b")
        report = self.assess(packet, source)
        self.assertEqual(report["status"], "ELIGIBLE_FOR_REVIEW")
        self.assertFalse(report["authorizes_run"])
