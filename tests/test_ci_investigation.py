"""Receipt-bound CI investigation with invented metadata and no log access."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from ci_collector.investigation import investigate
from fzkml_common import canonical, load
from gen.ci_event import COMMIT, CPU
from gen.ci_receipt import World
from support import ContractTest, copy, reseal
from test_ci_history import failed_then_green


class Investigation(ContractTest):
    def test_six_phase_hints_keep_only_ids_and_fixed_categories(self) -> None:
        world = World(CPU)
        world.attempts.clear()
        world.attempt("failure", validate="failure")
        job = world.attempts[0]["jobs"][0]
        examples = [
            ("compile", "COMPILATION"), ("run tests", "TEST"), ("validate schema", "SCHEMA"),
            ("install dependencies", "DEPENDENCY"), ("check resource limits", "RESOURCE_LIMIT"),
            ("set up job", "INFRASTRUCTURE"), ("compile something else", "UNCLASSIFIED"),
        ]
        job["steps"] = [
            {"number": number, "name": label, "status": "completed", "conclusion": "failure"}
            for number, (label, _) in enumerate(examples, 1)
        ]
        receipt = world.collect()[0]
        found = investigate(receipt, expected_head=COMMIT)
        self.assertEqual(found["payload"]["source_conclusion"], "failure")
        self.assertEqual(found["payload"]["head_comparison"], "MATCH")
        self.assertEqual(found["payload"]["receipt"], receipt["envelope"]["digest"])
        self.assertEqual(found["payload"]["independent_acceptance"], "NOT_OBTAINED")
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertNotIn(b"compile something else", canonical(found))
        steps = [item for item in found["payload"]["findings"] if item["step"] is not None]
        self.assertEqual([(item["step"], item["category"]) for item in steps],
                         [(number, category) for number, (_, category) in enumerate(examples, 1)])
        self.assertEqual([item["basis"] for item in steps], ["STEP_LABEL"] * 6 + ["SOURCE_CONCLUSION"])
        self.assertTrue(all(item["job_id"] == job["id"] for item in steps))

    def test_cancelled_timeout_and_startup_failure_come_from_the_source(self) -> None:
        for conclusion, category in (("cancelled", "CANCELLATION"), ("timed_out", "TIMEOUT"),
                                     ("startup_failure", "INFRASTRUCTURE")):
            world = World(CPU)
            world.attempts.clear()
            world.attempt(conclusion)
            payload = investigate(world.collect()[0])["payload"]
            self.assertEqual(payload["findings"][0], {
                "job_id": None, "step": None, "conclusion": conclusion, "category": category, "basis": "SOURCE_CONCLUSION",
            })
            self.assertEqual(payload["head_comparison"], "UNKNOWN")

    def test_retry_history_and_head_comparison_are_separate(self) -> None:
        first, retry = failed_then_green().collect()
        old = investigate(first, expected_head="b" * 40)["payload"]
        self.assertTrue(old["superseded_at_observation"])
        self.assertEqual(old["source_conclusion"], "failure")
        self.assertEqual(old["head_comparison"], "DIFFERENT")
        current = investigate(retry)["payload"]
        self.assertFalse(current["superseded_at_observation"])
        self.assertEqual(current["source_conclusion"], "success")
        self.assertEqual(current["findings"], [])

    def test_contradictory_collection_suppresses_failure_classification(self) -> None:
        world = World(CPU)
        world.other_checks = [world.check(999999, "validate", "success", head="b" * 40)]
        payload = investigate(world.collect()[0])["payload"]
        self.assertEqual(payload["collection"], "CONTRADICTORY")
        self.assertEqual(payload["collection_issues"], ["check_from_another_commit"])
        self.assertEqual(payload["findings"], [])

    def test_only_a_coherent_receipt_can_supply_findings(self) -> None:
        world = World(CPU)
        receipt = world.collect()[0]
        self.refused("unknown_kind", investigate, world.decide(receipt))
        self.refused("schema_violation", investigate, receipt, expected_head="main")
        changed = copy(receipt)
        changed["payload"]["run"]["latest_attempt"] = 2
        changed["payload"]["run"]["attempt"] = 3
        self.refused("contradictory_receipt", investigate, reseal(changed))

    def test_cli_writes_only_the_reproducible_record(self) -> None:
        receipt = World(CPU).collect()[0]
        with tempfile.TemporaryDirectory() as name:
            path = Path(name, "receipt.json")
            path.write_bytes(canonical(receipt))
            done = subprocess.run(
                [sys.executable, "-m", "ci_collector.investigation", str(path), "--expected-head", COMMIT],
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
                capture_output=True, check=True,
            )
        self.assertEqual(done.stderr, b"")
        self.assertEqual(load(done.stdout), investigate(receipt, expected_head=COMMIT))
