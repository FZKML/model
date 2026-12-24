"""The rule behind the isolation decision and the sizing arithmetic (#22)."""

import importlib.util
import json
import unittest
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).resolve().parents[1] / "docs" / "infra" / "isolation"
_spec = importlib.util.spec_from_file_location("isolation_evaluate", FOLDER / "evaluate.py")
assert _spec is not None and _spec.loader is not None
evaluate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evaluate)
GIB = 1 << 30


def candidate(**changes: tuple[str, str]) -> dict[str, Any]:
    facts = {name: {"answer": "yes", "basis": "measured"} for name in evaluate.REQUIRED}
    facts.update({name: {"answer": answer, "basis": basis} for name, (answer, basis) in changes.items()})
    return {"facts": facts}


class JudgeTest(unittest.TestCase):
    def test_each_missing_guarantee_disqualifies(self) -> None:
        for name in evaluate.REQUIRED:
            self.assertEqual(evaluate.judge(candidate(**{name: ("no", "design")})), ("DISQUALIFIED", [name]))

    def test_a_vendor_statement_is_not_a_measurement(self) -> None:
        for answer in (("yes", "published"), ("yes", "design"), ("unknown", "none")):
            self.assertEqual(evaluate.judge(candidate(reset_guaranteed=answer)), ("UNKNOWN", ["reset_guaranteed"]))

    def test_an_absent_fact_is_unknown(self) -> None:
        changed = candidate()
        del changed["facts"]["devices_approved"]
        self.assertEqual(evaluate.judge(changed), ("UNKNOWN", ["devices_approved"]))

    def test_contradictions_are_refused(self) -> None:
        for answer in (("unknown", "measured"), ("yes", "none"), ("maybe", "design")):
            with self.assertRaises(ValueError):
                evaluate.judge(candidate(reset_guaranteed=answer))

    def test_everything_measured_only_allows_a_review(self) -> None:
        self.assertEqual(evaluate.judge(candidate()), ("ELIGIBLE_FOR_REVIEW", []))

    def test_the_document_shows_the_computed_results(self) -> None:
        listed = json.loads((FOLDER / "candidates.json").read_text())["candidates"]
        text = (FOLDER / "README.md").read_text()
        for item in listed:
            result, _ = evaluate.judge(item)
            self.assertNotEqual(result, "ELIGIBLE_FOR_REVIEW")
            self.assertIn(f"| `{item['name']}` | {result} |", text)


class SizeTest(unittest.TestCase):
    MODEL = {
        "parameters": 32 * 10**9, "bits_per_weight": 4, "layers": 64, "kv_heads": 8, "head_size": 128,
        "kv_bits": 16, "context_tokens": 32768, "parallel": 2, "runtime_bytes": 2 * GIB,
    }

    def test_the_worked_example(self) -> None:
        found = evaluate.model_bytes(**self.MODEL)
        self.assertEqual((found["weights"], found["kv_per_token"], found["kv_cache"]), (16 * 10**9, 262144, 16 * GIB))
        self.assertEqual(found["total"], 16 * 10**9 + 18 * GIB)
        self.assertFalse(evaluate.fits(found["total"], installed=48 * GIB, reserved=8 * GIB))
        self.assertTrue(evaluate.fits(found["total"], installed=64 * GIB, reserved=8 * GIB))

    def test_unknown_sizes_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            evaluate.model_bytes(**{**self.MODEL, "layers": 0})

    def test_workers(self) -> None:
        self.assertEqual(evaluate.workers(jobs_per_hour=20, p95_seconds=600), 5)
        self.assertEqual(evaluate.workers(jobs_per_hour=0, p95_seconds=600), 0)


if __name__ == "__main__":
    unittest.main()
