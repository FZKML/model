"""The twelve control tests, and proof that every case can fail (#27)."""

import unittest
from collections.abc import Collection
from pathlib import Path
from unittest.mock import patch

from ci_controls.cases import CASES, CONTROLS
from ci_controls.collector import Collector
from ci_controls.doubles import BROKEN, Reference
from ci_controls.evidence import Evidence
from ci_controls.interface import Subject
from ci_controls.matrix import matrix, run, suite_digest

from fzkml_common import load, sha256, verify
from support import NOW


def statuses(subject: Subject, only: Collection[str] = tuple(CONTROLS)) -> dict[str, dict[str, str]]:
    return {
        control["id"]: {case["id"]: case["status"] for case in control["cases"]}
        for control in run(subject, only)
    }


class Suite(unittest.TestCase):
    def test_every_control_has_valid_and_invalid_cases(self) -> None:
        self.assertEqual(len(CONTROLS), 12)
        for control in CONTROLS:
            kinds = {case.valid for case in CASES if case.control == control}
            self.assertEqual(kinds, {True, False}, control)
        self.assertEqual(len({(case.control, case.id) for case in CASES}), len(CASES))

    def test_the_reference_satisfies_every_case(self) -> None:
        for control, cases in statuses(Reference()).items():
            for case, status in cases.items():
                self.assertEqual(status, "PASSED", f"{control}/{case}")

    def test_interruption_budget_must_reach_the_uninterrupted_path(self) -> None:
        with patch("ci_controls.cases._PATIENCE", 2):
            found = statuses(Reference(), ["c06"])
        self.assertEqual(found["c06"]["killed_at_every_line"], "FAILED")

    def test_every_case_is_failed_by_some_double(self) -> None:
        self.assertEqual({f"{case.control}/{case.id}" for case in CASES}, set(BROKEN))
        results = {double: statuses(double(), [control]) for control, double in BROKEN.values()}
        for name, (control, double) in BROKEN.items():
            self.assertEqual(results[double][control][name.split("/")[1]], "FAILED", f"{name} by {double.name}")

    def test_a_defect_shows_in_its_own_control_only(self) -> None:
        # c01 and c03 both download, so a change there may show in both.
        quick = [control for control in CONTROLS if control != "c06"]  # Nothing else runs its code.
        for control, double in {item[1]: item for item in BROKEN.values()}.values():
            if control == "c06":
                continue
            failed = {key for key, cases in statuses(double(), quick).items() if "FAILED" in cases.values()}
            allowed = {"c01", "c03"} if control in ("c01", "c03") else {control}
            self.assertLessEqual({control}, failed, double.name)
            self.assertLessEqual(failed, allowed, double.name)


class Matrices(unittest.TestCase):
    def seal(self, subject: Subject) -> dict:
        return verify(matrix(subject, created_at=NOW, source=None))

    def test_no_collector_means_not_assessed(self) -> None:
        record = self.seal(Subject())
        self.assertEqual({item["status"] for item in record["payload"]["controls"]}, {"NOT_ASSESSED"})
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(len(record["envelope"]["decision"]["reasons"]), 12)

    def test_even_a_clean_run_is_not_acceptance(self) -> None:
        record = self.seal(Reference())
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertIn("acceptance_not_obtained", record["envelope"]["decision"]["reasons"])

    def test_one_failure_is_not_averaged_away(self) -> None:
        record = self.seal(BROKEN["c12/moved_base"][1]())
        found = {item["id"]: item["status"] for item in record["payload"]["controls"]}
        self.assertEqual(found.pop("c12"), "FAILED")
        self.assertEqual(set(found.values()), {"PASSED"})
        self.assertEqual(record["envelope"]["decision"]["outcome"], "FAIL")
        self.assertEqual(record["envelope"]["decision"]["reasons"], ["c12_failed"])

    def test_a_missing_operation_is_open_not_passed(self) -> None:
        partial = type("Partial", (Reference,), {"name": "partial", "finish": Subject.finish})
        found = {item["id"]: item["status"] for item in self.seal(partial())["payload"]["controls"]}
        self.assertEqual((found["c09"], found["c08"]), ("NOT_ASSESSED", "PASSED"))

    def test_a_crash_is_not_a_refusal(self) -> None:
        def crash(*_: object) -> None:
            raise ValueError

        found = {item["id"]: item["status"] for item in run(type("Crashes", (Reference,), {"attribute": crash})())}
        self.assertEqual(found["c08"], "FAILED")


PUBLISHED = Path(__file__).parent.parent / "docs/verification/ci"


class Published(unittest.TestCase):
    """A result counts only for the cases and the adapter that produced it."""

    def test_published_matrices_are_current(self) -> None:
        for name, module in (("matrix", "collector"), ("evidence", "evidence")):
            found = sorted(PUBLISHED.glob(f"{name}-*.json"))
            self.assertTrue(found)
            adapter = sha256((Path(__file__).parent / f"ci_controls/{module}.py").read_bytes()).removeprefix("sha256:")
            for path in found:
                payload = load(path.read_bytes().strip())["payload"]
                self.assertEqual(payload["suite"], suite_digest())
                self.assertEqual(payload["subject"]["adapter"], f"ci_controls.{module}:{adapter}")
                self.assertTrue(payload["subject"]["commit"].startswith(path.stem.removeprefix(f"{name}-")))

    def test_the_code_still_gives_the_published_results(self) -> None:
        """All but c06, whose crashes take a minute. A change here needs a new run and a new matrix."""
        for name, subject in (("matrix", Collector()), ("evidence", Evidence())):
            (path,) = PUBLISHED.glob(f"{name}-*.json")
            published = {
                control["id"]: {case["id"]: case["status"] for case in control["cases"]}
                for control in load(path.read_bytes().strip())["payload"]["controls"] if control["id"] != "c06"
            }
            self.assertEqual(statuses(subject, tuple(published)), published)

    def test_switched_off_code_never_counts_for_the_collector(self) -> None:
        offered = {
            name: {
                control["id"] for control in load(path.read_bytes().strip())["payload"]["controls"]
                if control["status"] != "NOT_ASSESSED"
            }
            for name in ("matrix", "evidence") for path in PUBLISHED.glob(f"{name}-*.json")
        }
        self.assertFalse(offered["matrix"] & offered["evidence"])
