import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

import toy_reproduction as toy
from support import ACTOR, NOW, ContractTest, copy

from fzkml_common import seal, validate
from reproduction import compare, missing
from reproduction.observe import name, observe
from reproduction.reference import calculate
from reproduction.rehearse import execute, protocol, rehearse

ROOT = Path(__file__).resolve().parents[1]
# Computed once and written down. Another value on another machine is a finding, not a reason to edit this.
EXPECTED = {
    "binary32": [71394721792, -42949672960], "binary64": [0, 0],
    "fixed16": [-237842923520, 0], "fixed65536": [-42663936, 0],
}
RESOURCES = {"wall_ms": 50, "cpu_ms": 40, "peak_memory_bytes": 1 << 20}


def measured(run: dict, **changes: object) -> dict:
    return {**run, "schema_version": "1.1.0", "resources": RESOURCES, **changes}


class ReferenceTest(ContractTest):
    def test_expected_values(self) -> None:
        self.assertEqual(calculate(), EXPECTED)

    def test_the_formats_differ_as_theory_says(self) -> None:
        for seed in (1, 2, 3):
            found = calculate(seed=seed)
            # Every number has at most 24 fractional bits and the sum fits in 53, so binary64 is exact here.
            self.assertEqual(found["binary64"], [0, 0])
            # Integers add in any order. Each of the 4,096 roundings errs by at most half a unit.
            for scale in (16, 65536):
                error, order = found[f"fixed{scale}"]
                self.assertEqual(order, 0)
                self.assertLessEqual(abs(error), 4096 * (1 << 40) // (2 * scale))
        # Only a short floating-point format depends on the order.
        self.assertNotEqual(EXPECTED["binary32"][1], 0)
        self.assertNotEqual(calculate(seed=32), EXPECTED)


class RehearsalTest(ContractTest):
    def test_one_person_gets_no_second_operator(self) -> None:
        found = rehearse(ROOT)
        self.assertEqual([run["status"] for run in found["runs"]], ["completed", "completed"])
        for run in found["runs"]:
            validate(run, "environment/run-1.1.0.json")
            self.assertEqual({item["name"]: item["values"] for item in run["outputs"]}, EXPECTED)
            self.assertGreater(run["resources"]["peak_memory_bytes"], 0)
        findings = {item["question"]: item["status"] for item in found["delta"]["findings"]}
        self.assertNotIn("agrees", findings.values())
        self.assertEqual(findings["scientific_replication"], "not_assessed")
        codes = {item["code"] for item in found["delta"]["problems"]}
        self.assertLessEqual({"image_not_recorded", "planned_run_missing", "rule_not_approved"}, codes)
        self.assertIsNone(found["protocol"]["approval"])

    def test_failures_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "broken.py"
            for text, failure, limit in (
                ("raise SystemExit(3)", "exit_code_not_zero", 60), ("print('nonsense')", "output_not_understood", 60),
                ("print('{}')", "output_not_understood", 60), ("print('[]')", "output_not_understood", 60),
                ("while True: pass", "timeout", 1),
            ):
                script.write_text(text)
                status, reason, outputs, spent = execute(script, limit)
                self.assertEqual((status, reason, outputs), ("failed", failure, []), text)
                self.assertGreater(spent["wall_ms"], 0)
            script.write_text("raise SystemExit(3)")
            found = rehearse(ROOT, script=script)
            self.assertEqual({run["failure"] for run in found["runs"]}, {"exit_code_not_zero"})
            self.assertIn("run_not_completed", {item["code"] for item in found["delta"]["problems"]})

    def test_the_process_gets_no_environment(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "look.py"
            # LC_CTYPE is set by the interpreter itself.
            script.write_text(
                "import json, os\nn = len(set(os.environ) - {'LC_CTYPE'}) + len(os.listdir('.'))\n"
                "print(json.dumps({k: [n] for k in ('binary32', 'binary64', 'fixed16', 'fixed65536')}))"
            )
            self.assertEqual({tuple(item["values"]) for item in execute(script)[2]}, {(0,)})

    def test_observed_manifest(self) -> None:
        options = {"command": ["python"], "inputs": [], "randomness": []}
        found = observe(ROOT, "example.invalid/model", **options)
        self.assertIsNone(found["image"])
        self.assertIn("image_not_recorded", missing(found))
        given = observe(ROOT, "example.invalid/model", image=toy.PIN, **options)
        self.assertNotIn("image_not_recorded", missing(given))
        self.assertNotIn("toolchain_not_pinned", missing(given))
        self.assertEqual(name("Some(R) CPU @ 2.0 GHz"), "Some-R-CPU-2.0-GHz")
        self.assertEqual(name("()"), "unknown")
        with tempfile.TemporaryDirectory() as folder:
            self.refused("source_unavailable", observe, Path(folder), "example.invalid/model", **options)

    def test_a_missing_role_is_not_invented(self) -> None:
        manifest = toy.manifest()
        found = protocol(manifest, datetime(2030, 1, 1, tzinfo=UTC))
        validate(found, "environment/protocol-1.0.0.json")
        self.assertNotIn("image", {item["role"] for item in found["preservation"]})


class ResourcesTest(ContractTest):
    def test_resources_do_not_decide(self) -> None:
        plan = toy.protocol()
        runs = [measured(run) for run in toy.runs(plan)]
        at = "2030-02-01T00:00:00Z"
        before = compare(plan, [toy.manifest()], runs, at=at)
        self.assertEqual({item["question"]: item["status"] for item in before["findings"]}["second_operator"], "agrees")
        slow = copy(runs)
        slow[2]["resources"] = {**RESOURCES, "wall_ms": 10**6}
        slow[1]["resources"] = None
        self.assertEqual(compare(plan, [toy.manifest()], slow, at=at)["findings"], before["findings"])

    def test_versions(self) -> None:
        plan = toy.protocol()
        good = measured(toy.run(plan, "clean-1"))
        seal(kind="environment.run", subject_id="synthetic:run", payload=good, purpose="synthetic_test", actor=ACTOR,
             policy_epoch=0, created_at=NOW)
        at = "2030-02-01T00:00:00Z"
        for bad, code in (
            ({key: value for key, value in good.items() if key != "resources"}, "schema_violation"),
            ({**good, "schema_version": "1.0.0"}, "unknown_field"),
            ({**good, "schema_version": "2.0.0", "resources": None}, "schema_violation"),
            ({**good, "resources": {**RESOURCES, "wall_ms": -1}}, "schema_violation"),
        ):
            self.refused(code, compare, plan, [toy.manifest()], [bad], at=at)


if __name__ == "__main__":
    unittest.main()
