"""The rule that judges measurements of a host, and the documents around it (#22). No host was measured."""

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).resolve().parents[1] / "docs" / "infra" / "isolation"
_spec = importlib.util.spec_from_file_location("isolation_qualify", FOLDER / "qualify.py")
assert _spec is not None and _spec.loader is not None
qualify = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qualify)


def invented(candidate: str = "kvm_microvm_bare_metal") -> dict[str, Any]:
    """Made-up numbers that satisfy every limit."""
    results = qualify.template(candidate)
    results.update(measured_by="synthetic:one", judged_by="synthetic:two", raw_log_digest="sha256:" + "a" * 64,
                   operator_minutes_per_week=60, neighbour_ms={"quiet": [100] * 30, "flooded": [109] * 30})
    results["components"] = dict.fromkeys(results["components"], "sha256:" + "b" * 64)
    for item in results["workloads"].values():
        item.update(cold_start_ms=[5000] * 30, teardown_ms=[5000] * 30, wall_ms=[125] * 30, bare_wall_ms=[100] * 30,
                    peak_memory_bytes=[10] * 30, memory_limit_bytes=10, failures=0)
    results["checks"] = {name: [True] * count for name, count in qualify.CHECKS.items()}
    return results


class Judging(unittest.TestCase):
    def outcome(self, change: Callable[[dict[str, Any]], object], candidate: str = "kvm_microvm_bare_metal") -> Any:
        results = invented(candidate)
        change(results)
        return qualify.judge(results)

    def test_complete_results_only_allow_a_review(self) -> None:
        self.assertEqual(qualify.judge(invented()), ("ELIGIBLE_FOR_REVIEW", [], []))

    def test_an_empty_file_decides_nothing(self) -> None:
        for candidate in qualify.CANDIDATES:
            outcome, failed, missing = qualify.judge(qualify.template(candidate))
            self.assertEqual((outcome, failed), ("NO_DECISION", []))
            self.assertGreater(len(missing), 40)

    def test_every_limit_is_applied(self) -> None:
        def workload(**changes: Any) -> Callable[[dict[str, Any]], object]:
            return lambda results: results["workloads"]["testing"].update(changes)

        for name, change in (
            ("testing: cold_start_ms", workload(cold_start_ms=[1] * 28 + [5001] * 2)),
            ("testing: teardown_ms", workload(teardown_ms=[5001] * 30)),
            ("testing: overhead", workload(wall_ms=[126] * 30)),
            ("testing: memory", workload(peak_memory_bytes=[1] * 29 + [11])),
            ("testing: failures", workload(failures=1)),
            ("neighbour", lambda results: results["neighbour_ms"].update(flooded=[110] * 30)),
            ("operator time", lambda results: results.update(operator_minutes_per_week=61)),
        ):
            with self.subTest(name):
                self.assertEqual(self.outcome(change), ("DISQUALIFIED", [name], []))
        # One slow start in 30 is within the 95th percentile.
        self.assertEqual(self.outcome(workload(cold_start_ms=[1] * 29 + [9999]))[0], "ELIGIBLE_FOR_REVIEW")

    def test_each_check_must_hold_every_time(self) -> None:
        for name, count in qualify.CHECKS.items():
            with self.subTest(name):
                once = [True] * (count - 1) + [False]
                self.assertEqual(self.outcome(lambda r, name=name, once=once: r["checks"].update({name: once})),
                                 ("DISQUALIFIED", [name], []))
                for short in ([True] * (count - 1), ["yes"] * count, [1] * count, None):
                    self.assertEqual(self.outcome(lambda r, name=name, short=short: r["checks"].update({name: short})),
                                     ("NO_DECISION", [], [name]))

    def test_missing_measurements(self) -> None:
        for measure in ("cold_start_ms", "teardown_ms", "wall_ms", "bare_wall_ms", "peak_memory_bytes",
                        "memory_limit_bytes", "failures"):
            for value in ([5] * 29, [5.0] * 30, [0] * 30, None):
                with self.subTest((measure, value)):
                    found = self.outcome(lambda r, m=measure, v=value: r["workloads"]["emulation"].update({m: v}))
                    self.assertEqual((found[0], len(found[2])), ("NO_DECISION", 1))
        for name in ("raw_log_digest", "operator_minutes_per_week"):
            self.assertEqual(self.outcome(lambda r, name=name: r.update({name: None}))[0], "NO_DECISION")
        self.assertEqual(self.outcome(lambda r: r["components"].update(firmware="1.2"))[2], ["digest of firmware"])
        self.assertEqual(self.outcome(lambda r: r["neighbour_ms"].update(quiet=[]))[2], ["neighbour"])

    def test_nobody_judges_their_own_measurement(self) -> None:
        for name in ("synthetic:one", None, " "):
            self.assertEqual(self.outcome(lambda r, name=name: r.update(judged_by=name))[0], "NO_DECISION")

    def test_a_failure_is_not_hidden_by_missing_data(self) -> None:
        results = qualify.template()
        results["checks"]["network_unreachable"] = [False]
        self.assertEqual(qualify.judge(results)[0], "DISQUALIFIED")

    def test_a_physical_machine_has_more_time(self) -> None:
        def slow(results: dict[str, Any]) -> None:
            for item in results["workloads"].values():
                item.update(cold_start_ms=[1_800_000] * 30, teardown_ms=[1_800_000] * 30)

        self.assertEqual(self.outcome(slow, "physical_machine_reimaged")[0], "ELIGIBLE_FOR_REVIEW")
        self.assertEqual(self.outcome(slow, "guest_on_separate_mac")[0], "DISQUALIFIED")

    def test_another_shape_is_refused(self) -> None:
        for change in (
            lambda r: r.update(note="fine"), lambda r: r.pop("checks"), lambda r: r["checks"].pop("seed_differs"),
            lambda r: r.update(candidate="container_on_linux"), lambda r: r.update(plan_version="1.0.0"),
            lambda r: r["workloads"]["testing"].pop("failures"), lambda r: r["components"].update(extra=None),
            lambda r: r.update(checks=[]),
        ):
            with self.assertRaises(ValueError):
                self.outcome(change)
        with self.assertRaises(ValueError):
            qualify.judge([])

    def test_percentile_is_a_measured_value(self) -> None:
        self.assertEqual([qualify.percentile(list(range(1, 31)), percent) for percent in (50, 95, 100)], [15, 29, 30])

    def test_command_line(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            for content, code, word in ((invented(), 0, "ELIGIBLE"), (qualify.template(), 1, "NO_DECISION"), ([], 2, "REFUSED")):
                path.write_text(json.dumps(content))
                done = subprocess.run(["python3", str(FOLDER / "qualify.py"), str(path)], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stdout.startswith(word)), (code, True), done.stderr)


class Documents(unittest.TestCase):
    text = (FOLDER / "qualification.md").read_text()

    def test_names_and_limits_match_the_rule(self) -> None:
        for name in (*qualify.CHECKS, *qualify.COMPONENTS, *qualify.TIMES):
            self.assertIn(f"`{name}`", self.text)
        for name, count in re.findall(r"^\| `(\w+)` \|.*\| (\d+) \|$", self.text, re.M):
            self.assertEqual(qualify.CHECKS[name], int(count), name)
        for guest, machine in qualify.TIMES.values():
            self.assertIn(f"p95 at most {guest:,} for a guest, {machine:,} for a machine", self.text)
        plan = (FOLDER / "measurement-plan.md").read_text()
        self.assertIn(f"Version {qualify.PLAN_VERSION}.", plan)
        for name in qualify.WORKLOADS:
            self.assertIn(f"| `{name}` |", plan)

    def test_candidates_are_the_ones_still_possible(self) -> None:
        listed = {item["name"] for item in json.loads((FOLDER / "candidates.json").read_text())["candidates"]}
        self.assertLessEqual(set(qualify.CANDIDATES), listed)
        decision = (FOLDER / "owner-decision.md").read_text()
        for name in qualify.CANDIDATES:
            self.assertIn(f"`{name}`", decision)
        self.assertIn("**Decided: nothing yet.**", decision)

    @unittest.skipUnless(shutil.which("bash"), "needs bash")
    def test_shell_blocks_have_valid_syntax(self) -> None:
        blocks = re.findall(r"```bash\n(.*?)```", self.text, re.S)
        self.assertGreater(len(blocks), 8)
        for block in blocks:
            done = subprocess.run(["bash", "-n"], input=block, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_nothing_installs_or_downloads(self) -> None:
        commands = "\n".join(re.findall(r"```bash\n(.*?)```", self.text, re.S))
        self.assertNotRegex(commands, r"\b(curl|wget|apt|brew|dnf|pip|docker|terraform)\b")


if __name__ == "__main__":
    unittest.main()
