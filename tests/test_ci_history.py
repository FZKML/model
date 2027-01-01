"""Metadata that changes, disagrees or hides something while it is collected (#26). Offline."""

import multiprocessing
import tempfile
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

from ci_collector import Journal, PolicySnapshot, Response
from fzkml_common import ContractError, Ledger, canonical
from gen.ci_event import CI, COMMIT, CPU
from gen.ci_receipt import AFTER, BEFORE, END, START, World, policy
from support import ContractTest, copy, digest, reseal
from test_ci_receipt import Collected

RUN = "repos/FZKML/fzkml/actions/runs/101"


class Changing(World):
    """Runs ``after(path, count, answer)`` on each answer. ``count`` is how often the path was asked."""

    after: Callable[[str, int, Response], Response] = staticmethod(lambda path, count, answer: answer)

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        answer = super().get(path, params)
        self.queries = [*getattr(self, "queries", []), (path, params.get("ref"))]
        return self.after(path, self.requests.count(path), answer)


def edited(answer: Response, **changes: Any) -> Response:
    return Response(answer.status, {**answer.body, **changes})


def failed_then_green() -> World:
    world = World(CPU)
    world.attempts.clear()
    world.attempt("failure", proof="failure", **{"required-cpu": "failure"})
    world.attempt()
    return world


class Reading(Collected):
    def problems(self, world: World) -> tuple[str, list[str]]:
        receipt = world.collect()[0]
        self.assertEqual(self.outcome(world, receipt)[0], "NO_DECISION")
        found = receipt["payload"]["collection"]
        return found["state"], found["problems"]

    def test_a_retry_that_begins_meanwhile(self) -> None:
        for change in (
            {"run_attempt": 2}, {"status": "in_progress"}, {"conclusion": "failure"}, {"head_sha": "c" * 40},
            {"workflow_id": 12}, {"repository": {"id": 2, "full_name": "example/synthetic"}},
            {"updated_at": AFTER}, {"pull_requests": [{"number": 7}]},
        ):
            world = Changing(CPU)
            world.after = lambda path, count, answer, change=change: (
                edited(answer, **change) if path == RUN and count == 2 else answer)
            self.refused("run_changed_while_reading", world.collect)
        world = Changing(CPU)
        world.after = lambda path, count, answer: Response(502, None) if path == RUN and count == 2 else answer
        self.refused("run_unavailable", world.collect)

    def test_latest_attempt_must_agree_with_the_run_summary(self) -> None:
        for change in ({"conclusion": "cancelled"}, {"updated_at": AFTER}):
            world = Changing(CPU)
            world.attempt()
            world.after = lambda path, count, answer, change=change: (
                edited(answer, **change) if path == f"{RUN}/attempts/2" else answer)
            self.refused("run_changed_while_reading", world.collect)

    def test_three_pages(self) -> None:
        world = World(CI)
        world.page_limit = 6
        whole = world.collect()[0]["payload"]
        self.assertEqual([(row["page"], row["items"]) for row in whole["pages"] if row["endpoint"] == "job"],
                         [(1, 6), (2, 6), (3, len(CI["jobs"]) - 12)])
        self.assertEqual(whole["collection"]["state"], "COMPLETE")
        for page in (1, 2, 3):
            world.missing = {f"repos/FZKML/fzkml-os/actions/runs/101/attempts/1/jobs?{page}"}
            self.assertEqual(self.problems(world), ("INCOMPLETE", ["job_page_missing"]))

    def test_lists_that_change_or_do_not_add_up(self) -> None:
        jobs = f"{RUN}/attempts/1/jobs"
        total = len(CPU["jobs"])
        for change, expected in (
            (lambda count, body: {"total_count": total + (count > 1)}, ("INCOMPLETE", ["job_changed_while_reading", "job_page_missing"])),
            (lambda count, body: {"total_count": total - 2}, ("CONTRADICTORY", ["job_count_differs"])),
            (lambda count, body: {"jobs": [] if count == 2 else body["jobs"]}, ("INCOMPLETE", ["job_page_missing"])),
        ):
            world = Changing(CPU)
            world.page_limit = 4 if total == 5 else 3
            world.after = lambda path, count, answer, change=change: (
                edited(answer, **change(count, answer.body)) if path == jobs else answer)
            self.assertEqual(self.problems(world), expected)

    def test_job_and_check_must_agree(self) -> None:
        checks = f"repos/FZKML/fzkml/commits/{COMMIT}/check-runs"
        for change in ({"conclusion": "failure"}, {"name": "other"}):
            world = Changing(CPU)

            def differs(path: str, count: int, answer: Response, change: dict[str, str] = change) -> Response:
                if path != checks:
                    return answer
                first, *rest = answer.body["check_runs"]
                return edited(answer, check_runs=[{**first, **change}, *rest])

            world.after = differs
            self.assertEqual(self.problems(world), ("CONTRADICTORY", ["job_and_check_differ"]))

    def test_historical_green_check_cannot_replace_the_present_jobs_check(self) -> None:
        world = Changing(CPU)
        world.attempt()
        checks = f"repos/FZKML/fzkml/commits/{COMMIT}/check-runs"
        check_id = next(job["id"] for job in world.attempts[1]["jobs"] if job["name"] == "required-cpu")

        def without_latest(path, count, answer):
            if path != checks:
                return answer
            found = [item for item in answer.body["check_runs"] if item["id"] != check_id]
            return edited(answer, check_runs=found, total_count=len(found))

        world.after = without_latest
        outcome, reasons = self.outcome(world)
        self.assertEqual(outcome, "NO_DECISION")
        self.assertIn("context_missing", reasons)

    def test_a_result_before_the_end(self) -> None:
        world = World(CPU)
        world.other_checks = [{**world.check(1, "governance", "success"), "status": "in_progress"}]
        self.assertEqual(self.problems(world), ("CONTRADICTORY", ["conclusion_before_end"]))
        world.other_checks[0]["conclusion"] = None
        self.assertEqual(world.collect()[0]["payload"]["collection"]["state"], "COMPLETE")

    def test_an_artifact_of_another_run(self) -> None:
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False, "expires_at": None,
                "digest": None, "workflow_run": {"id": 101, "head_sha": COMMIT}}
        world = World(CPU)
        world.artifacts = [item]
        self.assertEqual(self.outcome(world)[0], "PASS")
        for change in ({"id": 102}, {"head_sha": "c" * 40}):
            world.artifacts = [{**item, "workflow_run": {**item["workflow_run"], **change}}]
            self.assertEqual(self.problems(world), ("CONTRADICTORY", ["artifact_from_another_run"]))

    def test_an_artifact_that_does_not_name_its_run(self) -> None:
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False, "expires_at": None, "digest": None}
        for source in (None, {}, {"id": 101}, {"head_sha": COMMIT}, {"id": None, "head_sha": COMMIT}):
            world = World(CPU)
            world.artifacts = [{**item, "workflow_run": source}]
            self.assertEqual(self.problems(world), ("INCOMPLETE", ["artifact_source_unknown"]))

    def test_retry_artifacts_only_count_when_bound_to_the_attempt(self) -> None:
        world = World(CPU)
        world.attempt()
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False, "expires_at": None,
                "digest": digest("a"), "workflow_run": {"id": 101, "head_sha": COMMIT}}
        expected = {"synthetic": digest("a")}
        world.artifacts = [item]
        first, retry = world.collect()
        self.assertEqual(retry["payload"]["artifacts"], [])
        self.assertIn("artifact_attempt", retry["payload"]["unavailable"])
        outcome, reasons = self.outcome(world, retry, expected_artifacts=expected)
        self.assertEqual(outcome, "NO_DECISION")
        self.assertIn("artifact_attempt_unknown", reasons)

        def bound(attempt):
            return {**item, "workflow_run": {**item["workflow_run"], "run_attempt": attempt, "repository_id": 1}}

        world.artifacts = [bound(1)]
        first, retry = world.collect()
        self.assertEqual([row["id"] for row in first["payload"]["artifacts"]], [1])
        self.assertFalse(retry["payload"]["artifacts"])
        self.assertIn("artifact_missing", self.outcome(world, retry, expected_artifacts=expected)[1])

        world.artifacts = [bound(2)]
        first, retry = world.collect()
        self.assertFalse(first["payload"]["artifacts"])
        self.assertEqual(self.outcome(world, retry, expected_artifacts=expected)[0], "PASS")
        old = copy(retry)
        old["payload"]["collector"]["config"] = first["payload"]["collector"]["config"]
        outcome, reasons = self.outcome(world, reseal(old), expected_artifacts=expected)
        self.assertEqual(outcome, "NO_DECISION")
        self.assertIn("artifact_attempt_unknown", reasons)

        for attempt in (True, 0, 3):
            world.artifacts = [bound(attempt)]
            self.assertIn("artifact_attempt_invalid", world.collect()[-1]["payload"]["collection"]["problems"])

    def test_expired_artifact_and_artifact_source_repository(self) -> None:
        world = World(CPU)
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False, "expires_at": END,
                "digest": None, "workflow_run": {"id": 101, "head_sha": COMMIT}}
        world.artifacts = [item]
        self.assertEqual(self.problems(world), ("INCOMPLETE", ["artifact_expired"]))
        world.artifacts = [{**item, "expires_at": None, "workflow_run": {**item["workflow_run"], "repository_id": 2}}]
        self.assertEqual(self.problems(world), ("CONTRADICTORY", ["artifact_from_another_run"]))

    def test_incomplete_artifact_metadata(self) -> None:
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False, "expires_at": None,
                "digest": digest("a")}
        for field in ("id", "name", "size_in_bytes", "expired", "expires_at"):
            world = World(CPU)
            world.artifacts = [{key: value for key, value in item.items() if key != field}]
            self.refused("malformed_metadata", world.collect)
        for change in ({"digest": "sha1:00"}, {"size_in_bytes": None}, {"size_in_bytes": -1}, {"name": None}):
            world = World(CPU)
            world.artifacts = [{**item, **change}]
            self.refused("schema_violation", world.collect)
        # GitHub may state no digest. The receipt says so, and nothing can then rely on that artifact.
        for without in ({**item, "digest": None}, {key: value for key, value in item.items() if key != "digest"}):
            world = World(CPU)
            world.artifacts = [without]
            self.assertIsNone(world.collect()[0]["payload"]["artifacts"][0]["digest"])
            self.assertEqual(self.outcome(world, expected_artifacts={"synthetic": digest("a")}),
                             ("NO_DECISION", {"artifact_digest_mismatch"}))

    def test_a_check_of_another_commit(self) -> None:
        world = World(CPU)
        world.other_checks = [world.check(1, "governance", "success", head="c" * 40)]
        self.assertEqual(self.problems(world), ("CONTRADICTORY", ["check_from_another_commit"]))

    def test_a_job_of_another_run(self) -> None:
        world = World(CPU)
        world.attempts[0]["jobs"][0]["run_id"] = 102
        self.assertEqual(self.problems(world), ("CONTRADICTORY", ["job_from_another_attempt"]))

    def test_a_run_that_ends_before_it_starts(self) -> None:
        world = World(CPU)
        run = world.run
        with mock.patch.object(world, "run", lambda number: {**run(number), "updated_at": BEFORE}):
            self.assertIn("run_ends_before_start", self.problems(world)[1])

    def test_a_total_that_is_missing_or_no_number(self) -> None:
        for name in ("attempts/1/jobs", "check-runs", "artifacts"):
            for total in (None, "5"):
                world = Changing(CPU)
                world.artifacts = [{"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False,
                                    "expires_at": None}]
                world.after = lambda path, count, answer, name=name, total=total: (
                    edited(answer, total_count=total) if path.endswith(name) else answer)
                self.refused("malformed_metadata", world.collect)

    def test_a_page_served_twice(self) -> None:
        world = Changing(CPU)
        world.page_limit = 2
        pages: dict[str, Response] = {}
        world.after = lambda path, count, answer: (
            pages.setdefault(path, answer) if path.endswith("/jobs") else answer)
        state, problems = self.problems(world)
        self.assertEqual(state, "CONTRADICTORY")
        self.assertIn("duplicate_job", problems)

    def test_two_apps_that_disagree_about_one_required_name(self) -> None:
        for conclusion, expected in (("failure", "NO_DECISION"), ("cancelled", "NO_DECISION"), ("success", "PASS")):
            world = World(CPU)
            world.other_checks = [world.check(1, "required-cpu", conclusion, app=7)]
            receipt = world.collect(policy("required-cpu", app=None))[0]
            outcome, reasons = self.outcome(world, receipt)
            self.assertEqual(outcome, expected)
            self.assertEqual("required_check_contradictory" in reasons, expected != "PASS")


class Identity(Collected):
    """Every attempt is of the same run: one repository, workflow, event, commit and tree."""

    CHANGES: tuple[dict[str, Any], ...] = (
        {"id": 102}, {"repository": {"id": 2, "full_name": "FZKML/fzkml"}}, {"workflow_id": 12},
        {"path": ".github/workflows/other.yml"}, {"event": "schedule"}, {"head_sha": "c" * 40},
        {"head_commit": {"tree_id": "f" * 40}}, {"head_commit": None},
    )

    def test_an_attempt_of_something_else(self) -> None:
        for number in (1, 2):
            for change in self.CHANGES:
                world = Changing(CPU)
                world.attempt()
                world.after = lambda path, count, answer, change=change, number=number: (
                    edited(answer, **change) if path == f"{RUN}/attempts/{number}" else answer)
                self.refused("wrong_run", world.collect)

    def test_a_run_of_another_repository(self) -> None:
        world = World(CPU)
        run = world.run
        for repository, code in (({"id": 2, "full_name": "FZKML/fzkml"}, "wrong_run"), (None, "malformed_metadata")):
            with mock.patch.object(world, "run", lambda number, it=repository: {**run(number), "repository": it}):
                self.refused(code, world.collect)


class WorkflowVersion(Collected):
    PATH = f"repos/FZKML/fzkml/contents/{CPU['workflow']['path']}"

    def world(self, event: str, other: Response | None) -> Changing:
        world = Changing(CPU, event)
        world.after = lambda path, count, answer: (
            other if other and path == self.PATH and world.queries[-1][1] == "d" * 40 else answer)
        return world

    def test_a_pull_request_runs_the_merged_workflow(self) -> None:
        same = self.world("pull_request", None)
        self.assertEqual(self.outcome(same)[0], "PASS")
        self.assertEqual([ref for path, ref in same.queries if path == self.PATH], [COMMIT, "d" * 40])
        for other, problem in ((Response(200, {"sha": "0" * 40}), "workflow_version_unknown"),
                               (Response(404, None), "workflow_file_missing")):
            world = self.world("pull_request", other)
            receipt = world.collect()[0]
            self.assertIsNone(receipt["payload"]["workflow"]["blob"])
            self.assertEqual(receipt["payload"]["collection"]["problems"], [problem])
            self.assertIn("contract_unknown", self.outcome(world, receipt)[1])

    def test_pull_request_target_runs_the_base(self) -> None:
        world = self.world("pull_request_target", Response(200, {"sha": "0" * 40}))
        world.pull_requests = World(CPU, "pull_request").pull_requests
        self.assertEqual(world.collect()[0]["payload"]["workflow"]["blob"], "0" * 40)

    def test_a_push_runs_its_own_commit(self) -> None:
        world = self.world("push", None)
        world.collect()
        self.assertEqual([ref for path, ref in world.queries if path == self.PATH], [COMMIT])

    def test_toolchain_that_differs_is_unknown(self) -> None:
        world = Changing(CPU, "pull_request")
        world.after = lambda path, count, answer: (
            edited(answer, content="Zm9v") if path.endswith("toml") and world.queries[-1][1] == "d" * 40 else answer)
        receipt = world.collect()[0]["payload"]
        self.assertEqual((receipt["toolchain"], receipt["collection"]["state"]), ({"rust": None}, "COMPLETE"))


class PolicyHistory(ContractTest):
    def test_a_change_during_the_run(self) -> None:
        world = World(CPU)
        during = PolicySnapshot(START, "branch_protection", (("other", 1),))
        for extra, known in (([], "KNOWN"), ([during], "UNKNOWN")):
            found = world.collect(policy("required-cpu") + extra)[0]["payload"]["policy"]
            self.assertEqual(found["at_run"], known)
        # One before and one after, each from only one source, is not a pair for either.
        halves = [PolicySnapshot(BEFORE, "rulesets", ()), PolicySnapshot(AFTER, "branch_protection", ())]
        self.assertEqual(world.collect(halves)[0]["payload"]["policy"]["at_run"], "UNKNOWN")

    def test_a_snapshot_exactly_at_the_edges_counts(self) -> None:
        world = World(CPU)
        found = world.collect(policy("required-cpu", times=(START, END)))[0]["payload"]["policy"]
        self.assertEqual(found["at_run"], "KNOWN")


class History(Collected):
    def test_an_attempt_cannot_arrive_without_its_past(self) -> None:
        first, second = failed_then_green().collect()
        journal = Journal(Ledger())
        self.refused("earlier_attempt_missing", journal.record, [second])
        self.assertEqual(journal.attempts(101), [])
        self.assertEqual(journal.record([first, second]), 2)

    def test_the_same_receipts_again(self) -> None:
        receipts, ledger = failed_then_green().collect(), Ledger()
        journal = Journal(ledger)
        self.assertEqual(journal.record([*receipts, *receipts]), 2)
        self.assertEqual(journal.record(failed_then_green().collect()), 0)
        self.assertEqual(len(journal.attempts(101)), 2)

    def test_each_attempt_that_did_not_finish_well(self) -> None:
        """The run's own conclusion, one job's, and both. None of them passes, and a later success keeps the trace."""
        for conclusion in ("cancelled", "timed_out", "action_required", "stale", "neutral"):
            for run, job in ((conclusion, "success"), ("success", conclusion), (conclusion, conclusion)):
                world = World(CPU)
                world.attempts.clear()
                world.attempt(run, proof=job)
                world.attempt()
                first, second = world.collect()
                self.assertEqual(self.outcome(world, first)[0], "NO_DECISION")
                self.assertIn("newer_attempt_exists", self.outcome(world, first)[1])
                outcome, reasons = self.outcome(world, second)
                self.assertEqual((outcome, "earlier_attempt_failed" in reasons), ("PASS", run != "success"))

    def test_a_conclusion_that_github_adds_later(self) -> None:
        world = World(CPU)
        world.attempts.clear()
        world.attempt("success", proof="brand_new")
        self.refused("schema_violation", world.collect)

    def test_the_past_cannot_be_retold(self) -> None:
        world, journal = failed_then_green(), Journal(Ledger())
        journal.record(world.collect()[:1])
        world.attempts[0]["conclusion"] = "success"
        self.refused("immutable_attempt", journal.record, world.collect()[1:])
        self.assertEqual([item["payload"]["run"]["conclusion"] for item in journal.attempts(101)], ["failure"])

    def test_a_green_retry_after_cancelled_and_skipped(self) -> None:
        world = World(CPU)
        world.attempts.clear()
        for conclusion in ("failure", "cancelled", "skipped", "success"):
            world.attempt(conclusion, proof=conclusion)
        receipts = world.collect()
        outcomes = [self.outcome(world, item)[0] for item in receipts]
        self.assertEqual(outcomes, ["FAIL", "NO_DECISION", "NO_DECISION", "PASS"])
        self.assertEqual(world.decide(receipts[-1])["payload"]["earlier_failures"], [1, 2, 3])

    def test_same_metadata_in_another_order(self) -> None:
        world, turned = failed_then_green(), failed_then_green()
        for item in turned.attempts:
            item["jobs"].reverse()
        self.assertEqual(list(map(canonical, world.collect())), list(map(canonical, turned.collect())))

    def test_two_collectors_at_once(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "journal.db"
            Ledger(path).close()
            context = multiprocessing.get_context("fork")
            results = context.Queue()
            workers = [context.Process(target=_record, args=(path, results)) for _ in range(4)]
            for worker in workers:
                worker.start()
            counts = sorted(results.get(timeout=60) for _ in workers)
            for worker in workers:
                worker.join()
            self.assertEqual(counts, [0, 0, 0, 2])
            store = Ledger(path)
            self.addCleanup(store.close)
            self.assertEqual([item["payload"]["run"]["attempt"] for item in Journal(store).attempts(101)], [1, 2])


def _record(path: Path, results: Any) -> None:
    store = Ledger(path)
    try:
        results.put(Journal(store).record(failed_then_green().collect()))
    except ContractError as error:
        results.put(error.code)
    finally:
        store.close()


if __name__ == "__main__":
    unittest.main()
