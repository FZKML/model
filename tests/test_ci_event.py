"""CI adapters: status kinds stay apart and bad sidecars change nothing (#25)."""

import unittest
from typing import Any

from gen.ci_event import (
    CI, CORE_RESULTS, CPU, GOVERNANCE, core, core_bundle, jobs, os_adapter, os_bundle, platform,
    result, run, sidecar,
)
from support import NOW, ContractTest

SECRET = "ghp_" + "A" * 36


class Contracts(ContractTest):
    def test_required_checks_have_a_job(self) -> None:
        names = {job["name"] for item in core.CONTRACTS.values() for job in item["jobs"]}
        self.assertLessEqual({"governance", "dco", "required-cpu"}, names)
        self.assertIn("ci-summary", {job["name"] for job in CI["jobs"]})

    def test_hosted_baseline_never_runs_on_push_or_pull_request(self) -> None:
        job = next(item for item in CI["jobs"] if item["name"].endswith("hosted-baseline"))
        found = {
            event: core.expectation(job, event)
            for event in ("push", "pull_request", "schedule", "workflow_dispatch")
        }
        self.assertEqual(found, {"push": "SKIPS", "pull_request": "SKIPS", "schedule": "RUNS",
                                 "workflow_dispatch": "UNKNOWN"})

    def test_a_lane_plan_settles_a_pull_request(self) -> None:
        lane = next(item for item in CI["jobs"] if item["lane"] == "kernel")
        self.assertEqual(core.expectation(lane, "pull_request"), "UNKNOWN")
        self.assertEqual(core.expectation(lane, "pull_request", {"kernel": True}), "RUNS")
        self.assertEqual(core.expectation(lane, "pull_request", {"kernel": False}), "SKIPS")


class Projection(ContractTest):
    def test_sidecar_uses_tighter_global_and_contract_limits(self) -> None:
        data = sidecar(CPU)
        contract = {**CPU, "max_sidecar_bytes": len(data) - 1}
        self.refused("too_large", core.read_sidecar, data, contract, run(contract))

        contract = {**CPU, "max_sidecar_bytes": 1 << 20}
        data = sidecar(contract)
        exact = data.ljust(64 << 10)
        self.assertEqual(core.read_sidecar(exact, contract, run(contract))["run_id"], run(contract)["id"])
        self.refused("too_large", core.read_sidecar, exact + b" ", contract, run(contract))

    def test_malformed_run_metadata(self) -> None:
        good = {"workflow_blob": CPU["workflow"]["blob"], "created_at": NOW}
        for change in ({"head_commit": None}, {"head_sha": None}):
            self.refused("malformed_metadata", core.project, run(CPU, **change), jobs(CPU), **good)
        self.refused("unknown_workflow", core.project, run(CPU, path=None), jobs(CPU), **good)
        self.refused("malformed_metadata", core.project, run(CPU), [{"name": "proof"}], **good)
        self.refused("malformed_metadata", core.project, None, [], **good)
        self.refused("malformed_metadata", os_adapter.project, None, [], **good)

    def test_run_and_jobs_belong_together(self) -> None:
        good = {"workflow_blob": CPU["workflow"]["blob"], "created_at": NOW}
        evil = run(CPU, repository={"full_name": "evil/fzkml"})
        self.refused("wrong_repository", core.project, evil, jobs(CPU), **good)
        for change in ({"run_id": 102}, {"run_attempt": 2}, {"head_sha": "c" * 40}):
            rows = [{**row, **change} for row in jobs(CPU)]
            self.refused("wrong_run", core.project, run(CPU), rows, **good)

    def test_green_run_with_missing_or_unfinished_jobs(self) -> None:
        good = {"workflow_blob": CPU["workflow"]["blob"], "created_at": NOW}
        without = [row for row in jobs(CPU) if row["name"] != "required-cpu"]
        for rows, finding in (([], "expected_job_missing"), (without, "expected_job_missing"),
                              (jobs(CPU, proof="timed_out"), "job_not_finished_in_green_run")):
            self.assertIn(finding, core.project(run(CPU), rows, **good)["payload"]["findings"])
        self.assertEqual(core.project(run(CPU), jobs(CPU), **good)["payload"]["findings"], [])

    def test_statuses_stay_separate(self) -> None:
        for bundle in (core_bundle(), os_bundle()):
            payload = bundle["payload"]
            self.assertEqual(payload["workflow_status"]["conclusion"], "success")
            self.assertEqual(payload["telemetry"]["status"], "ACCEPTED")
            self.assertTrue(payload["results"])
            self.assertEqual(payload["scientific_acceptance"], "NOT_OBTAINED")
            self.assertEqual(bundle["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_sidecar_never_changes_the_source_status(self) -> None:
        for conclusion in ("success", "failure", "cancelled"):
            seen = []
            for data in (None, b"{", sidecar(CPU, results=CORE_RESULTS)):
                record = core.project(run(CPU, conclusion=conclusion), jobs(CPU, proof="failure"),
                                      workflow_blob=CPU["workflow"]["blob"], created_at=NOW, sidecar=data)
                seen.append((record["payload"]["workflow_status"], record["payload"]["jobs"]))
            self.assertEqual(seen[0][0]["conclusion"], conclusion)
            self.assertTrue(all(item == seen[0] for item in seen))

    def rejected(self, contract: dict[str, Any], data: bytes) -> str:
        """The reason a sidecar was refused, after checking that nothing of it was kept."""
        adapter = core if contract is CPU else os_adapter
        payload = adapter.project(run(contract), jobs(contract), created_at=NOW, sidecar=data,
                                  workflow_blob=contract["workflow"]["blob"])["payload"]
        self.assertEqual(payload["telemetry"]["status"], "REJECTED")
        self.assertEqual((payload["results"], payload["platform"]), ([], None))
        return str(payload["telemetry"]["reason"])

    def test_refused_sidecars(self) -> None:
        one = result("test:1", "validate")
        other = {"family": "ovmf", "sha256": "sha256:" + "0" * 64}
        for reason, contract, data in (
            ("conflicting_result", CPU, sidecar(CPU, results=[one, {**one, "outcome": "FAIL"}])),
            ("duplicate_result", CPU, sidecar(CPU, results=[one, one])),
            ("contract_mismatch", CPU, sidecar(CPU, contract="sha256:" + "0" * 64)),
            ("workflow_mismatch", CPU, sidecar(CPU, workflow_blob="0" * 40)),
            ("wrong_run", CPU, sidecar(CPU, attempt=2)),
            ("wrong_run", CPU, sidecar(CPU, commit="c" * 40)),
            ("unknown_job", CPU, sidecar(CPU, results=[result("test:1", "elsewhere")])),
            ("unknown_field", CPU, sidecar(CPU, witness=[1, 2])),
            ("malformed_json", CPU, b"{"),
            ("too_large", CPU, b" " * (CPU["max_sidecar_bytes"] + 1)),
            ("secret_marker", CPU, sidecar(CPU, results=[result("x:" + SECRET, "validate")])),
            ("secret_marker", CPU, sidecar(CPU, SYNTHETIC_SECRET="x")),
            ("platform_mismatch", CPU, sidecar(CPU, platform=platform())),
            ("firmware_mismatch", CI, sidecar(CI, platform=platform(firmware=other))),
            ("toolchain_mismatch", CI, sidecar(CI, platform=platform(toolchain="1.0.0"))),
        ):
            with self.subTest(reason):
                self.assertEqual(self.rejected(contract, data), reason)

    def test_unavailable_job_cannot_report_a_pass(self) -> None:
        contract = core.CONTRACTS[".github/workflows/language.yml"]
        job = next(item["name"] for item in contract["jobs"] if item["family"] == "unavailable")
        self.refused("unavailable_reported_as_pass", core.read_sidecar,
                     sidecar(contract, results=[result("x:1", job)]), contract, run(contract))
        record = core.project(run(contract), jobs(contract), created_at=NOW,
                              workflow_blob=contract["workflow"]["blob"])
        self.assertIn("green_job_means_unavailable", record["payload"]["findings"])

    def test_other_workflow_bytes_or_unknown_jobs_are_refused(self) -> None:
        self.refused("workflow_mismatch", core_bundle, workflow_blob="0" * 40)
        self.refused("unknown_workflow", core.project, run(CI, path=".github/workflows/new.yml"), [],
                     workflow_blob="0" * 40, created_at=NOW)
        blob = CPU["workflow"]["blob"]
        extra = [*jobs(CPU), {**jobs(CPU)[0], "name": "new"}]
        self.refused("unknown_job", core.project, run(CPU), extra, workflow_blob=blob, created_at=NOW)
        self.refused("duplicate_job", core.project, run(CPU), jobs(CPU) * 2, workflow_blob=blob,
                     created_at=NOW)

    def test_findings(self) -> None:
        def found(contract: dict[str, Any], rows: list[Any], data: bytes | None = None) -> list[str]:
            adapter = core if contract is not CI else os_adapter
            return list(adapter.project(run(contract), rows, created_at=NOW, sidecar=data,
                                        workflow_blob=contract["workflow"]["blob"])["payload"]["findings"])

        self.assertIn("conditional_job_skipped", found(GOVERNANCE, jobs(GOVERNANCE)))
        self.assertIn("expected_job_skipped", found(CPU, jobs(CPU, proof="skipped")))
        self.assertIn("job_failed_in_green_run", found(CPU, jobs(CPU, proof="failure")))
        failed = sidecar(CPU, results=[result("test:1", "validate", "FAIL")])
        self.assertIn("failed_result_in_green_job", found(CPU, jobs(CPU), failed))
        passed = sidecar(CPU, results=[result("test:1", "validate")])
        self.assertIn("passed_result_without_green_job", found(CPU, jobs(CPU, validate="failure"), passed))

    def test_uncalled_lane_appears_under_its_caller(self) -> None:
        rows = [row for row in jobs(CI) if not row["name"].startswith("kernel")]
        rows.append({**rows[0], "name": "kernel", "conclusion": "skipped"})
        payload = os_adapter.project(run(CI, "pull_request"), rows, created_at=NOW, lanes={"kernel": False},
                                     workflow_blob=CI["workflow"]["blob"])["payload"]
        self.assertEqual([row["expected"] for row in payload["jobs"] if row["name"] == "kernel"], ["SKIPS"])


if __name__ == "__main__":
    unittest.main()
