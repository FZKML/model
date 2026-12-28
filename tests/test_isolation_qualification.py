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


NOW = "2030-01-31T00:00:00Z"


def digest(number: int) -> str:
    return f"sha256:{number:064x}"


def invented(candidate: str = "kvm_microvm_bare_metal") -> dict[str, Any]:
    """Made-up numbers that satisfy every limit."""
    results = qualify.template(candidate)
    results.update(raw_log_digest=digest(1), judged_log_digest=digest(1), judged_at="2030-01-30T00:00:00Z",
                   operator_minutes_per_week=60, neighbour_ms={"quiet": [100] * 30, "flooded": [109] * 30})
    results["people"] = {
        "measurer": {"id": "synthetic:one", "controller": "synthetic-org-a", "interests": ["built_backend", "measured"]},
        "judge": {"id": "synthetic:two", "controller": "synthetic-org-b", "interests": []},
    }
    architectures, system = qualify.HOSTS[candidate]
    results["host"] = {"architecture": architectures[0], "system": system, "virtualization": "none"}
    parts = {name: digest(number) for number, name in enumerate(qualify.COMPONENTS, 10)}
    if qualify.CANDIDATES[candidate] == "machine":
        parts.update(hypervisor="none", vmm="none")
    for day, stage in enumerate(results["stages"].values(), 1):
        stage.update(machine=digest(2), components=dict(parts), started_at=f"2030-01-{day:02}T00:00:00Z",
                     ended_at=f"2030-01-{day:02}T12:00:00Z")
    for item in results["workloads"].values():
        item.update(input_digest=digest(3), cold_start_ms=[5000] * 30, teardown_ms=[5000] * 30, wall_ms=[125] * 30, bare_wall_ms=[100] * 30,
                    peak_memory_bytes=[10] * 30, memory_limit_bytes=10, failures=0)
    results["checks"] = {name: [True] * count for name, count in qualify.CHECKS.items()}
    return results


class Judging(unittest.TestCase):
    def outcome(self, change: Callable[[dict[str, Any]], object], candidate: str = "kvm_microvm_bare_metal") -> Any:
        results = invented(candidate)
        change(results)
        return qualify.judge(results, NOW)

    def test_complete_results_only_allow_a_review(self) -> None:
        self.assertEqual(qualify.judge(invented(), NOW), ("ELIGIBLE_FOR_REVIEW", [], []))

    def test_an_empty_file_decides_nothing(self) -> None:
        for candidate in qualify.CANDIDATES:
            outcome, failed, missing = qualify.judge(qualify.template(candidate), NOW)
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
        self.assertEqual(self.outcome(lambda r: r["stages"]["record"]["components"].update(firmware="1.2"))[2], ["digest of firmware"])
        self.assertEqual(self.outcome(lambda r: r["workloads"]["testing"].update(input_digest=None))[2], ["testing: digest of input"])
        self.assertEqual(self.outcome(lambda r: r["neighbour_ms"].update(quiet=[]))[2], ["neighbour"])

    def test_nobody_judges_their_own_measurement(self) -> None:
        for change in (
            {"id": "synthetic:one"}, {"id": None}, {"id": " "}, {"controller": "Synthetic-Org-A "}, {"controller": None},
            {"interests": None}, {"interests": ["none"]}, *({"interests": [name]} for name in qualify.INTERESTS),
        ):
            with self.subTest(change):
                found = self.outcome(lambda r, change=change: r["people"]["judge"].update(change))
                self.assertEqual((found[0], found[1], len(found[2])), ("NO_DECISION", [], 1))
        # The one who measured may have built things, but has to say so.
        self.assertEqual(self.outcome(lambda r: r["people"]["measurer"].update(interests=None))[0], "NO_DECISION")
        self.assertEqual(self.outcome(lambda r: r.update(judged_log_digest=digest(9)))[2], ["a judge who read this raw log"])

    def test_old_evidence(self) -> None:
        results = invented()
        last = "2030-04-01T00:00:00Z"  # 90 days after the first stage began
        self.assertEqual(qualify.judge(results, last)[0], "ELIGIBLE_FOR_REVIEW")
        self.assertEqual(qualify.judge(results, "2030-04-01T00:00:01Z"), ("NO_DECISION", [], ["measurements from the last 90 days"]))
        # Repeating only the last stage does not make the others young again.
        results["stages"]["hostile"].update(started_at="2030-04-20T00:00:00Z", ended_at="2030-04-21T00:00:00Z")
        results["judged_at"] = "2030-04-22T00:00:00Z"
        self.assertEqual(qualify.judge(results, "2030-04-23T00:00:00Z")[2], ["measurements from the last 90 days"])

    def test_times_that_cannot_be(self) -> None:
        for change in (
            lambda r: r["stages"]["timing"].update(started_at="2030-01-01T06:00:00Z"),
            lambda r: r["stages"]["hostile"].update(ended_at="2030-01-04T00:00:00Z", started_at="2030-01-04T01:00:00Z"),
            lambda r: r.update(judged_at="2030-01-02T00:00:00Z"), lambda r: r.update(judged_at="2030-02-01T00:00:00Z"),
        ):
            self.assertEqual(self.outcome(change)[2], ["stages that follow each other and end before now"])
        for value in (None, "", 5, "2030-01-01", "2030-1-1T00:00:00Z", "2030-01-01T00:00:00+01:00"):
            self.assertEqual(self.outcome(lambda r, value=value: r["stages"]["record"].update(started_at=value))[2],
                             ["times of every stage and of the judgement"])
        with self.assertRaises(ValueError):
            qualify.judge(invented(), "today")

    def test_another_machine_in_between(self) -> None:
        for stage in qualify.STAGES:
            found = self.outcome(lambda r, stage=stage: r["stages"][stage].update(machine=digest(99)))
            self.assertEqual(found, ("NO_DECISION", [], ["one machine in every stage"]))
            for name in qualify.COMPONENTS:
                found = self.outcome(lambda r, s=stage, n=name: r["stages"][s]["components"].update({n: digest(99)}))
                self.assertEqual(found, ("NO_DECISION", [], [f"one {name} in every stage"]))
        self.assertEqual(self.outcome(lambda r: r["stages"]["timing"].update(machine=None))[2], ["digest of machine"])

    def test_a_host_that_is_something_else(self) -> None:
        for change in ({"virtualization": "kvm"}, {"virtualization": None}, {"system": "macos"}, {"architecture": "riscv64"}):
            self.assertEqual(self.outcome(lambda r, change=change: r["host"].update(change))[2],
                             ["a host that is the named candidate"])
        self.assertEqual(self.outcome(lambda r: r["host"].update(architecture="x86_64"), "guest_on_separate_mac")[0], "NO_DECISION")

    def test_one_digest_for_two_components(self) -> None:
        def same(results: dict[str, Any]) -> None:
            for stage in results["stages"].values():
                stage["components"]["vmm"] = stage["components"]["hypervisor"]

        self.assertEqual(self.outcome(same)[2], ["a digest of its own for each component"])
        # On a Mac both are the system.
        self.assertEqual(self.outcome(same, "guest_on_separate_mac")[0], "ELIGIBLE_FOR_REVIEW")
        # A machine without guests has neither, and has to say so.
        self.assertEqual(self.outcome(same, "physical_machine_reimaged")[0], "ELIGIBLE_FOR_REVIEW")
        self.assertEqual(self.outcome(lambda r: r["stages"]["record"]["components"].update(vmm=digest(5)),
                                      "physical_machine_reimaged")[2], ["digest of vmm"])

    def test_no_contradiction_hides_a_failure(self) -> None:
        def both(results: dict[str, Any]) -> None:
            results["stages"]["timing"]["machine"] = digest(99)
            results["checks"]["marker_gone_after_kill"][3] = False

        self.assertEqual(self.outcome(both)[:2], ("DISQUALIFIED", ["marker_gone_after_kill"]))

    def test_a_failure_is_not_hidden_by_missing_data(self) -> None:
        results = qualify.template()
        results["checks"]["network_unreachable"] = [False]
        self.assertEqual(qualify.judge(results, NOW)[0], "DISQUALIFIED")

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
            lambda r: r["workloads"]["testing"].pop("failures"), lambda r: r["stages"]["record"]["components"].update(extra=None),
            lambda r: r.update(checks=[]), lambda r: r["people"]["judge"].update(approved=True), lambda r: r["stages"].pop("hostile"),
        ):
            with self.assertRaises(ValueError):
                self.outcome(change)
        with self.assertRaises(ValueError):
            qualify.judge([], NOW)

    def test_percentile_is_a_measured_value(self) -> None:
        self.assertEqual([qualify.percentile(list(range(1, 31)), percent) for percent in (50, 95, 100)], [15, 29, 30])

    def test_command_line(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            good = json.dumps(invented())
            twice = good.replace('"candidate"', '"candidate": "physical_machine_reimaged", "candidate"')
            for text, when, code, word in (
                (good, [NOW], 0, "ELIGIBLE"), (good, ["2031-01-01T00:00:00Z"], 1, "NO_DECISION"), (good, ["soon"], 2, "REFUSED"),
                (json.dumps(qualify.template()), [], 1, "NO_DECISION"), ("[]", [], 2, "REFUSED"), (twice, [NOW], 2, "REFUSED"),
            ):
                path.write_text(text)
                done = subprocess.run(["python3", str(FOLDER / "qualify.py"), str(path), *when], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stdout.startswith(word)), (code, True), done.stderr)


class Documents(unittest.TestCase):
    text = (FOLDER / "qualification.md").read_text()

    def test_names_and_limits_match_the_rule(self) -> None:
        for name in (*qualify.CHECKS, *qualify.COMPONENTS, *qualify.TIMES, *qualify.STAGES, *qualify.INTERESTS):
            self.assertIn(f"`{name}`", self.text)
        for name, count in re.findall(r"^\| `(\w+)` \|.*\| (\d+) \|$", self.text, re.M):
            self.assertEqual(qualify.CHECKS[name], int(count), name)
        for guest, machine in qualify.TIMES.values():
            self.assertIn(f"p95 at most {guest:,} for a guest, {machine:,} for a machine", self.text)
        self.assertIn(f"older than {qualify.VALID_DAYS} days", self.text)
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
