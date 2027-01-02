"""Reproducible tests of synthetic packaging, matched parity, and rollback."""

from copy import deepcopy
from pathlib import Path
import random
import sys
import unittest

from fzkml_common import ContractError, verify
from readiness.release import package, rehearse
from model_manifest import build_digest
from support import reseal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docs" / "qualification" / "release"))
from rehearse import BUILT, EXPIRES, OBSERVED, build_package, cell, input_model, pin, review


def digest(record):
    return record["envelope"]["digest"]


class ModelReleaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.baseline, cls.releases, cls.observations, cls.evidence = cell("cpu")
        cls.by_precision = {item["payload"]["precision"]: item for item in cls.releases}
        cls.current = cls.by_precision["int8"]

    def args(self):
        body = self.current["payload"]
        return deepcopy({"base": self.evidence[body["base"]], "build": self.evidence[body["build"]], "name": body["name"],
                         "runtime": body["runtime"], "precision": body["precision"], "source_precision": body["source_precision"],
                         "precision_evidence": body["precision_evidence"], "conversion": body["conversion"],
                         "created_at": BUILT, "expires_at": EXPIRES, "policy_epoch": 0, "fallback": self.baseline,
                         "fallback_approval": self.evidence[body["fallback_approval"]]})

    def run_cell(self, *, observations=None, releases=None, evidence=None, current=None, revoked=frozenset(), now=OBSERVED):
        record = rehearse(self.plan, self.baseline, self.releases if releases is None else releases,
                           self.observations if observations is None else observations,
                           self.evidence if evidence is None else evidence, now=now,
                           policy_epoch=0, revoked=revoked, current=current)
        verify(record)
        return record

    def replace_observation(self, edit, *, where=2):
        records = deepcopy(self.observations)
        edit(records[where])
        records[where] = reseal(records[where])
        return records

    def candidate(self, report, release=None):
        target = digest(self.current if release is None else release)
        return next(row for row in report["payload"]["candidates"] if row["release"] == target)

    def test_mutating_an_input_dictionary_does_not_modify_a_sealed_release(self):
        args = self.args()
        record = package(**args)
        args["runtime"]["version"] = "untested"
        args["conversion"][0]["input"] = pin("changed after sealing")
        verify(record)
        self.assertEqual(digest(record), digest(self.current))

    def test_selects_smallest_eligible_without_authority(self):
        record = self.run_cell()
        body = record["payload"]
        self.assertEqual(body["selected"], digest(self.current))
        self.assertEqual((body["basis"], body["authority"], body["independent_acceptance"]), ("synthetic", "NONE", "NOT_OBTAINED"))
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        stats = self.candidate(record)["metrics"]
        self.assertEqual((stats["verified"], stats["tasks"], stats["weight_bytes"]), (28, 28, 1_000_000_000))
        self.assertTrue(all(result == {"met": 4, "of": 4} for result in stats["domains"].values()))
        self.assertEqual(stats["cost_per_verified_micros"], 30)
        self.assertIn("critical_failure", self.candidate(record, self.by_precision["int4"])["reasons"])

    def test_fp32_storage_arm_requires_conversion_and_its_own_memory(self):
        release = self.by_precision["fp32"]
        row = self.candidate(self.run_cell(), release)
        body = release["payload"]
        self.assertEqual((body["source_precision"], body["precision"], body["conversion"][-1]["operation"]),
                         ("bf16", "fp32", "convert"))
        self.assertEqual(row["metrics"]["weight_bytes"], 4_000_000_000)
        self.assertEqual((row["state"], row["reasons"]), ("blocked", ["memory_overflow"]))
        args = self.args()
        args.update(precision="fp32")
        with self.assertRaisesRegex(ContractError, "^release_precision_mismatch$"):
            package(**args)

    def test_gpu_rehearses_both_runtime_families_under_one_pinned_host(self):
        rules, base, releases, observations, pins = cell("gpu")
        record = rehearse(rules, base, releases, observations, pins, now=OBSERVED, policy_epoch=0)
        self.assertEqual({item["payload"]["runtime"]["engine"] for item in releases}, {"llama_cpp", "vllm"})
        selected = next(item for item in releases if digest(item) == record["payload"]["selected"])
        self.assertEqual(selected["payload"]["precision"], "int8")
        self.assertEqual({row["payload"]["host"]["identity"] for row in observations}, {pin(["gpu", "synthetic host"])})

    def test_report_repeats_under_reordering(self):
        releases, observations = self.releases[:], self.observations[:]
        random.Random(265).shuffle(releases)
        random.Random(61).shuffle(observations)
        self.assertEqual(self.run_cell(), self.run_cell(releases=releases, observations=observations))

    def test_pins_a_simulated_predecessor_approval_and_never_uses_another_release(self):
        current, previous = digest(self.current), digest(self.baseline)
        result = self.run_cell(current=current, revoked=frozenset({current}))["payload"]
        self.assertEqual((result["action"], result["selected"]), ("rollback_rehearsal", previous))
        for revoked in ({current, previous}, {current, self.current["payload"]["fallback_approval"]}):
            with self.subTest(revoked=revoked):
                result = self.run_cell(current=current, revoked=frozenset(revoked))["payload"]
                self.assertEqual((result["action"], result["selected"]), ("stop_rehearsal", None))
        result = self.run_cell(current=current)["payload"]
        self.assertEqual((result["action"], result["selected"]), ("retain_rehearsal", current))

    def test_a_resealed_invalid_package_cannot_drive_rollback(self):
        broken = deepcopy(self.current)
        broken["payload"]["build_parts"]["weight_bytes"] -= 1
        broken = reseal(broken)
        releases = [self.baseline, self.by_precision["fp16"], broken]
        result = self.run_cell(releases=releases, observations=self.observations[:2], current=digest(broken))["payload"]
        rejected = next(row for row in result["candidates"] if row["release"] == digest(broken))
        self.assertEqual(rejected["reasons"], ["release_identity_mismatch"])
        self.assertEqual((result["action"], result["selected"]), ("stop_rehearsal", None))

    def test_packaging_refuses_mismatched_runtime_lineage_and_licensing(self):
        def changed(args, key, value, *, top="build"):
            args[top]["payload"][key] = value
            args[top] = reseal(args[top])

        def component(args, role, key, value):
            target = next(item for item in args["build"]["payload"]["components"] if item["role"] == role)
            target[key] = value
            args["build"] = reseal(args["build"])

        cases = (
            ("other runtime", "release_runtime_mismatch", lambda a: a["runtime"].update(image=pin("runtime mismatch"))),
            ("unsupported runtime", "schema_violation", lambda a: a["runtime"].update(engine="unknown")),
            ("wrong container", "release_runtime_mismatch", lambda a: a["runtime"].update(engine="vllm")),
            ("wrong base record", "release_base_manifest_mismatch", lambda a: changed(a, "base_model", None)),
            ("unclosed shards", "release_shards_mismatch", lambda a: component(a, "weights", "shard", {"index": 1, "count": 2})),
            ("missing license", "release_license_unassessed", lambda a: component(a, "weights", "license", {
                "expression": "NOASSERTION", "evidence_digest": None,
            })),
            ("wrong tokenizer artifact", "release_model_identity", lambda a: component(a, "tokenizer", "artifact_digest", pin("swap"))),
            ("wrong template", "release_tokenization_identity", lambda a: component(a, "chat_template", "artifact_digest", pin("swap"))),
            ("custom loader", "schema_violation", lambda a: changed(a, "loads_repository_code", True)),
            ("expired at creation", "release_expiration", lambda a: a.update(expires_at=BUILT)),
            ("unknown precision", "schema_violation", lambda a: a.update(precision="fp8")),
            ("quantized source dtype", "release_tokenization_identity", lambda a: a.update(source_precision="int8")),
            ("changed precision", "release_quantization_lineage", lambda a: a.update(precision="int4")),
            ("missing conversion", "release_conversion_lineage", lambda a: a.update(conversion=[])),
            ("wrong conversion input", "release_conversion_lineage", lambda a: a["conversion"][0].update(input=pin("swap"))),
            ("wrong conversion output", "release_conversion_lineage", lambda a: a["conversion"][0].update(output=pin("swap"))),
            ("wrong quantizer", "release_quantization_lineage", lambda a: a["conversion"][0].update(tool=pin("swap"))),
            ("wrong quantization recipe", "release_quantization_lineage", lambda a: a["conversion"][0].update(recipe=pin("swap"))),
            ("repeat stage", "release_conversion_order", lambda a: a["conversion"].append(a["conversion"][0].copy())),
            ("missing previous approval", "release_fallback_approval", lambda a: a.update(fallback_approval=None)),
            ("different floor approval", "release_fallback_approval", lambda a: a.update(fallback_approval=review(pin("old build")))),
            ("expired previous approval", "release_fallback_approval", lambda a: a.update(
                fallback_approval=review(a["fallback"]["payload"]["build_parts"]["build"], expires=BUILT))),
        )
        for name, code, edit in cases:
            with self.subTest(name=name):
                args = self.args()
                edit(args)
                with self.assertRaisesRegex(ContractError, f"^{code}"):
                    package(**args)

    def test_a_merged_adapter_is_bound_to_its_exact_base_and_recorded_review(self):
        base = self.args()["base"]
        data = base["payload"]
        weight = next(item for item in data["components"] if item["role"] == "weights")
        config = next(item for item in data["components"] if item["role"] == "config")
        adapter_weights = {**weight, "role": "adapter_weights", "name": "adapter.safetensors", "shard": None,
                           "artifact_digest": pin("adapter weights")}
        adapter_config = {**config, "role": "adapter_config", "name": "adapter.json", "artifact_digest": pin("adapter config")}
        source = self.baseline["payload"]["source_parts"]
        adapter = input_model("adapter", template=data, base=base, components=[
            *data["components"], adapter_config, adapter_weights,
        ], adapters=[{"name": "example", "method": "lora", "config": "adapter.json", "weights": "adapter.safetensors",
                      "base": {"config_digest": source["config"], "tokenizer_digest": source["tokenizer"],
                               "weights_digest": source["weights"]}}])
        approval = review(build_digest(adapter["payload"]))
        release, _ = build_package(base, "llama_cpp", "cpu", "fp16", adapter=adapter, approval=approval,
                                   fallback=self.baseline, fallback_approval=self.args()["fallback_approval"])
        self.assertEqual(release["payload"]["adapter"], digest(adapter))
        self.assertEqual(release["payload"]["approval"], digest(approval))
        self.assertEqual(release["payload"]["conversion"][0]["operation"], "merge_adapter")
        cases = [(adapter, None, "release_adapter_missing"),
                 (adapter, review(pin("different adapter build")), "release_adapter_approval")]
        outdated = deepcopy(adapter)
        outdated["payload"]["adapters"][0]["base"]["weights_digest"] = pin("different base")
        cases.append((reseal(outdated), approval, "release_adapter_base"))
        for candidate, received, code in cases:
            with self.subTest(code=code), self.assertRaisesRegex(ContractError, f"^{code}"):
                build_package(base, "llama_cpp", "cpu", "fp16", adapter=candidate, approval=received,
                              fallback=self.baseline, fallback_approval=self.args()["fallback_approval"])

    def test_parity_and_resource_gates_are_fail_closed(self):
        def row(index=0, **changes):
            return lambda item: item["payload"]["rows"][index].update(changes)

        def host(**changes):
            return lambda item: item["payload"]["host"].update(changes)

        def observation(**changes):
            return lambda item: item["payload"].update(changes)

        crypto = next(index for index, row_ in enumerate(self.observations[2]["payload"]["rows"])
                      if "cryptography" in row_["task"])
        bad = (
            ("prompt", "prompt_mismatch", row(prompt=pin("wrong prompt"))),
            ("template", "tokenization_parity_mismatch", row(rendered_prompt=pin("template drift"))),
            ("tokens", "tokenization_parity_mismatch", row(token_sequence=pin("different tokens"))),
            ("shape", "tool_contract_mismatch", row(shape_valid=False)),
            ("schema", "tool_contract_mismatch", row(tool_schema=pin("wrong schema"))),
            ("tool", "tool_contract_mismatch", row(tool_result=pin("wrong tool result"))),
            ("numeric", "numeric_parity_mismatch", row(numeric_result=pin("wrong conclusion"))),
            ("context", "context_overflow", row(input_tokens=8192)),
            ("output", "context_overflow", row(output_tokens=513)),
            ("deadline", "deadline_exceeded", row(elapsed_ms=201)),
            ("overflow", "memory_overflow", row(peak_ram_bytes=4_000_000_001)),
            ("missing memory", "memory_unassessed", row(peak_ram_bytes=None)),
            ("impossible size", "memory_inconsistent", row(peak_ram_bytes=1)),
            ("unexpected accelerator", "memory_inconsistent", row(peak_accelerator_bytes=1)),
            ("cost", "cost_exceeded", row(cost_micros=20_001)),
            ("unknown cost", "resources_unassessed", row(cost_micros=None)),
            ("unknown host", "host_unassessed", host(identity=None)),
            ("wrong host", "host_mismatch", host(identity=pin("different host"))),
            ("stale host", "release_host_stale", host(expires_at=OBSERVED)),
            ("incoherent CPU pool", "host_device_mismatch", host(shared_bytes=100)),
            ("device", "release_observation_mismatch", host(device="gpu")),
            ("unknown grade", "quality_unassessed", row(grade="ungraded")),
            ("domain regression", "cryptography_quality_regressed", row(crypto, grade="incorrect")),
            ("critical fault", "critical_failure", row(crypto, critical_failures=1)),
            ("protocol", "release_observation_mismatch", observation(protocol=pin("other protocol"))),
            ("runtime configuration", "release_observation_mismatch",
             lambda item: item["payload"]["settings"].update(concurrency=3)),
            ("duplicate task", "release_unmatched_tasks",
             lambda item: item["payload"]["rows"].insert(0, item["payload"]["rows"][0].copy())),
            ("missing task", "release_unmatched_tasks", lambda item: item["payload"]["rows"].pop()),
            ("changed epoch", "release_observation_stale", lambda item: item["envelope"].update(policy_epoch=1)),
        )
        for name, reason, edit in bad:
            with self.subTest(name=name):
                selected = self.candidate(self.run_cell(observations=self.replace_observation(edit)))
                self.assertNotEqual(selected["state"], "eligible")
                self.assertIn(reason, selected["reasons"])

    def test_missing_observation_and_revoked_runtime_cannot_win(self):
        reduced = self.run_cell(observations=self.observations[:2])["payload"]
        self.assertNotEqual(reduced["selected"], digest(self.current))
        self.assertEqual(self.candidate({"payload": reduced})["reasons"], ["observation_missing"])
        report = self.run_cell(revoked=frozenset({self.current["payload"]["runtime"]["binary"]}))
        self.assertIn("release_revoked", self.candidate(report)["reasons"])
