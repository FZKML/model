"""Receipts keep every attempt and never qualify a run by themselves (#26)."""

import unittest
from datetime import datetime, timedelta
from typing import Any
from unittest import mock

from ci_collector import HttpsTransport, Journal, Verdict, expectation, observe_policy, policy_at, require_metadata
from ci_collector.transport import Response
from fzkml_common import Ledger, Record, canonical, sha256
from gen.ci_event import CI, COMMIT, CPU, GOVERNANCE, core, os_adapter
from gen.ci_receipt import AFTER, BEFORE, END, START, World, policy
from gen.machine import tampered
from support import ContractTest, copy
from trust_support import LATER, T1
from verdict_support import VerdictWorld

JOBS = "repos/FZKML/fzkml/actions/runs/101/attempts/1/jobs"


class Accepts:
    """Stands in for #24: accepts exactly the records it was given."""

    def __init__(self, *records: Record) -> None:
        self.digests = {record["envelope"]["digest"] for record in records}

    def accepts(self, record: Record) -> bool:
        return record["envelope"]["digest"] in self.digests


class Collected(ContractTest):
    def outcome(self, world: World, receipt: Record | None = None, **options: Any) -> tuple[str, set[str]]:
        """The decision even when the receipt itself was accepted: acceptance cannot repair evidence."""
        receipt = receipt or world.collect()[-1]
        record = world.decide(receipt, **{"acceptance": Accepts(receipt), **options})
        decision = record["envelope"]["decision"]
        return decision["outcome"], set(decision["reasons"])


class Collection(Collected):
    def test_complete_run_needs_independent_acceptance(self) -> None:
        for contract in (CPU, CI):
            world = World(contract)
            receipt = world.collect()[0]
            self.assertEqual(receipt["payload"]["collection"], {"state": "COMPLETE", "problems": []})
            self.assertEqual(receipt["envelope"]["decision"]["outcome"], "NO_DECISION")
            alone = world.decide(receipt)["envelope"]["decision"]
            self.assertEqual((alone["outcome"], alone["reasons"]),
                             ("NO_DECISION", ["independent_acceptance_missing"]))
            self.assertEqual(self.outcome(world)[0], "PASS")

    def test_pages_are_all_read_or_reported(self) -> None:
        world = World(CPU)
        world.page_limit = 2
        self.assertEqual(world.collect()[0]["payload"]["collection"]["state"], "COMPLETE")
        world.missing = {f"{JOBS}?2"}
        receipt = world.collect()[0]
        self.assertEqual(receipt["payload"]["collection"]["problems"], ["job_page_missing"])
        self.assertEqual(self.outcome(world, receipt)[0], "NO_DECISION")

    def test_missing_metadata_is_incomplete(self) -> None:
        base = "repos/FZKML/fzkml"
        for path, problem in (
            (f"{base}/commits/{COMMIT}/check-runs", "check_page_missing"),
            (f"{base}/actions/runs/101/artifacts", "artifact_page_missing"),
            (f"{base}/contents/.github/workflows/cpu.yml", "workflow_file_missing"),
        ):
            world = World(CPU)
            world.missing = {path}
            receipt = world.collect()[0]
            self.assertIn(problem, receipt["payload"]["collection"]["problems"])
            self.assertEqual(self.outcome(world, receipt)[0], "NO_DECISION")

    def test_unavailable_attempt_is_not_dropped(self) -> None:
        world = World(CPU)
        world.attempt()
        world.missing = {"repos/FZKML/fzkml/actions/runs/101/attempts/1"}
        self.refused("attempt_unavailable", world.collect)

    def test_duplicate_job_is_contradictory(self) -> None:
        for same_id in (True, False):
            world = World(CPU)
            rows = world.attempts[0]["jobs"]
            rows.append({**rows[0], "id": rows[0]["id"] if same_id else 9999, "conclusion": "failure"})
            receipt = world.collect()[0]
            self.assertEqual(receipt["payload"]["collection"]["state"], "CONTRADICTORY")
            self.assertEqual(self.outcome(world, receipt)[0], "NO_DECISION")

    def test_job_of_another_attempt_is_contradictory(self) -> None:
        world = World(CPU)
        world.attempts[0]["jobs"][0]["run_attempt"] = 2
        self.assertIn("job_from_another_attempt", world.collect()[0]["payload"]["collection"]["problems"])

    def test_expired_artifact(self) -> None:
        world = World(CPU)
        world.artifacts = [{"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": True,
                            "expires_at": BEFORE, "digest": "sha256:" + "0" * 64}]
        self.assertEqual(self.outcome(world)[0], "NO_DECISION")
        world.artifacts[0]["expired"] = False  # The date alone is enough.
        self.assertEqual(self.outcome(world)[0], "NO_DECISION")
        world.artifacts[0]["expires_at"] = AFTER
        self.assertEqual(self.outcome(world)[0], "PASS")
        world.artifacts[0]["expired"] = True  # And so is the flag.
        self.assertEqual(self.outcome(world)[0], "NO_DECISION")

    def test_pull_request_base_must_be_known(self) -> None:
        world = World(CPU, "pull_request")
        receipt = world.collect()[0]
        self.assertEqual(receipt["payload"]["pull_request"], {"number": 7, "base": "d" * 40, "head": COMMIT})
        self.assertIn("merge_commit", receipt["payload"]["unavailable"])
        world.pull_requests = []
        self.assertIn("pull_request_unknown", self.outcome(world)[1])

    def test_pull_request_at_another_commit(self) -> None:
        world = World(CPU, "pull_request")
        world.pull_requests[0]["head"] = {"sha": "c" * 40}
        receipt = world.collect()[0]
        self.assertEqual(receipt["payload"]["collection"],
                         {"state": "INCOMPLETE", "problems": ["pull_request_at_another_commit"]})
        self.assertEqual(self.outcome(world, receipt)[0], "NO_DECISION")

    def test_moved_or_unknown_base(self) -> None:
        world = World(CPU, "pull_request")
        self.assertEqual(self.outcome(world)[0], "PASS")
        self.assertEqual(self.outcome(world, current_base="c" * 40), ("NO_DECISION", {"stale_base"}))
        self.assertEqual(self.outcome(world, current_base=None), ("NO_DECISION", {"base_freshness_unknown"}))
        self.assertEqual(self.outcome(World(CPU), current_base=None)[0], "PASS")  # a push has no base

    def test_expected_artifacts(self) -> None:
        world, good = World(CPU), "sha256:" + "0" * 64
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False,
                "expires_at": AFTER, "digest": good}
        for artifacts, digest, reason in (
            ([], good, "artifact_missing"), ([item], "sha256:" + "1" * 64, "artifact_digest_mismatch"),
            ([{**item, "digest": None}], good, "artifact_digest_mismatch"),
            ([item, {**item, "id": 2}], good, "artifact_ambiguous"),
        ):
            world.artifacts = artifacts
            self.assertEqual(self.outcome(world, expected_artifacts={"synthetic": digest}),
                             ("NO_DECISION", {reason}))
        world.artifacts = [item]
        self.assertEqual(self.outcome(world, expected_artifacts={"synthetic": good})[0], "PASS")

    def test_secrets_and_malformed_metadata_are_refused(self) -> None:
        world = World(CPU)
        world.attempts[0]["jobs"][0]["steps"][0]["name"] = "echo ghp_" + "A" * 36
        self.refused("secret_marker", world.collect)
        world = World(CPU)
        del world.attempts[0]["jobs"][0]["labels"]
        self.refused("malformed_metadata", world.collect)

    def test_people_are_not_named(self) -> None:
        self.assertNotIn("synthetic-person", str(World(CPU).collect()))


class Retries(Collected):
    def retried(self) -> World:
        world = World(CPU)
        world.attempts.clear()
        world.attempt("failure", proof="failure", **{"required-cpu": "failure"})
        world.attempt()
        return world

    def test_green_retry_keeps_the_failure(self) -> None:
        world = self.retried()
        first, second = world.collect()
        self.assertEqual(second["payload"]["earlier_attempts"], [
            {"attempt": 1, "conclusion": "failure", "receipt": first["envelope"]["digest"]}])
        self.assertEqual(self.outcome(world, first)[0], "FAIL")
        outcome, reasons = self.outcome(world, second)
        self.assertEqual(outcome, "PASS")
        self.assertIn("earlier_attempt_failed", reasons)
        self.assertEqual(world.decide(second)["payload"]["earlier_failures"], [1])

    def test_old_green_attempt_does_not_outlive_a_newer_one(self) -> None:
        world = World(CPU)
        world.attempt("failure", proof="failure")
        self.assertEqual(self.outcome(world, world.collect()[0]), ("NO_DECISION", {"newer_attempt_exists"}))

    def test_journal_is_append_only(self) -> None:
        world, journal = self.retried(), Journal(Ledger())
        receipts = world.collect()
        self.assertEqual((journal.record(receipts), journal.record(receipts)), (2, 0))
        world.attempt("failure", proof="failure")
        self.assertEqual(journal.record(world.collect()), 1)
        self.assertEqual([item["payload"]["run"]["conclusion"] for item in journal.attempts(101)],
                         ["failure", "success", "failure"])
        world.attempts[0] = {"conclusion": "success", "jobs": [
            {**job, "id": job["id"] - 1000, "run_attempt": 1} for job in world.attempts[1]["jobs"]]}
        self.refused("immutable_attempt", journal.record, world.collect())
        world.missing = {JOBS}
        self.refused("incomplete_receipt", journal.record, world.collect())
        self.assertEqual(len(journal.attempts(101)), 3)

    def test_retry_of_another_required_check(self) -> None:
        world = World(CPU)
        world.other_checks = [world.check(1, "governance", "failure"), world.check(2, "governance", "success")]
        receipt = world.collect(policy("required-cpu", "governance"))[0]
        outcome, reasons = self.outcome(world, receipt)
        self.assertEqual(outcome, "PASS")
        self.assertIn("earlier_check_failed", reasons)

    def test_later_result_of_the_same_required_check(self) -> None:
        for conclusion, expected in (("failure", "NO_DECISION"), ("cancelled", "NO_DECISION"),
                                     (None, "NO_DECISION"), ("success", "PASS")):
            world = World(CPU)
            world.other_checks = [world.check(999999, "required-cpu", conclusion)]
            outcome, reasons = self.outcome(world)
            self.assertEqual(outcome, expected)
            self.assertNotIn("earlier_check_failed", reasons)
            self.assertEqual("newer_check_not_successful" in reasons, expected != "PASS")

    def test_journal_refuses_a_changed_artifact(self) -> None:
        world, journal = World(CPU), Journal(Ledger())
        item = {"id": 1, "name": "synthetic", "size_in_bytes": 3, "expired": False,
                "expires_at": AFTER, "digest": "sha256:" + "0" * 64}
        world.artifacts = [item]
        journal.record(world.collect())
        world.artifacts = [{**item, "digest": "sha256:" + "1" * 64}]
        self.refused("immutable_attempt", journal.record, world.collect())
        world.artifacts = [item, {**item, "id": 2}]  # a retry adds to the same list
        world.attempt()
        self.assertEqual(journal.record(world.collect()), 1)


class Required(Collected):
    def test_optional_skip_is_not_a_missing_result(self) -> None:
        world = World(CI)
        jobs = {job["name"]: job for job in world.decide(world.collect()[0])["payload"]["jobs"]}
        self.assertEqual(jobs["fixtures / hosted-baseline"], {
            "name": "fixtures / hosted-baseline", "expected": "SKIPS", "conclusion": "skipped",
            "state": "AS_EXPECTED"})

    def test_optional_skip_never_satisfies_a_required_context(self) -> None:
        world = World(CI)
        receipt = world.collect(policy("fixtures / hosted-baseline"))[0]
        self.assertEqual(world.decide(receipt)["payload"]["contexts"][0]["state"], "NOT_APPLICABLE")
        self.assertEqual(self.outcome(world, receipt), ("NO_DECISION", {"no_required_context_satisfied"}))

    def test_missing_and_skipped_required_jobs(self) -> None:
        for conclusion, reason in ((None, "job_missing"), ("skipped", "job_unexpected")):
            world = World(CPU)
            world.attempts.clear()
            world.attempt(proof=conclusion)
            outcome, reasons = self.outcome(world)
            self.assertEqual(outcome, "NO_DECISION")
            self.assertIn(reason, reasons)

    def test_required_context_from_another_app(self) -> None:
        world = World(CPU)
        self.assertEqual(self.outcome(world, world.collect(policy("required-cpu", app=1))[0]),
                         ("NO_DECISION", {"context_wrong_source", "no_required_context_satisfied"}))
        self.assertIn("context_missing", self.outcome(world, world.collect(policy("required-cpu", "new"))[0])[1])

    def test_skip_in_another_workflow_needs_a_current_contract(self) -> None:
        world = World(CPU)
        world.other_checks = [world.check(1, "dco", "skipped")]
        receipt = world.collect(policy("required-cpu", "dco"))[0]
        self.assertIn("context_unexplained_skip", self.outcome(world, receipt)[1])
        old = {"governance": GOVERNANCE}
        self.assertIn("context_unexplained_skip", self.outcome(world, receipt, other_contracts=old)[1])
        read_here = {"governance": {**GOVERNANCE, "revision": COMMIT}}
        self.assertEqual(self.outcome(world, receipt, other_contracts=read_here)[0], "PASS")

    def test_cancelled_is_undecided_and_failure_is_a_fact(self) -> None:
        for conclusion, expected in (("cancelled", "NO_DECISION"), ("timed_out", "NO_DECISION"),
                                     ("failure", "FAIL")):
            world = World(CPU)
            world.attempts.clear()
            world.attempt(conclusion, proof=conclusion)
            self.assertEqual(self.outcome(world)[0], expected)

    def test_green_jobs_do_not_outvote_the_run(self) -> None:
        for conclusion in ("failure", "cancelled", "startup_failure", None):
            world = World(CPU)
            world.attempts.clear()
            world.attempt(conclusion)
            self.assertEqual(self.outcome(world), ("NO_DECISION", {"run_not_successful"}))

    def test_called_workflows_must_be_the_ones_in_the_contract(self) -> None:
        world = World(CI)
        run = world.run
        with mock.patch.object(world, "run", lambda number: {**run(number), "referenced_workflows": []}):
            self.assertEqual(self.outcome(world), ("NO_DECISION", {"contract_unknown"}))

    def test_a_job_named_after_its_caller_counts_unless_skipped(self) -> None:
        for conclusion, expected in (("failure", "FAIL"), ("cancelled", "NO_DECISION"), ("skipped", "PASS")):
            world = World(CI)
            world.attempts[0]["jobs"].append(world.job(77, "kernel", conclusion, 1))
            self.assertEqual(self.outcome(world)[0], expected)

    def test_a_receipt_that_contradicts_itself(self) -> None:
        world = World(CPU)
        receipt = world.collect()[0]
        run = receipt["payload"]["run"]
        for changes in ({"collection": {"state": "COMPLETE", "problems": ["job_page_missing"]}},
                        {"run": {**run, "status": "in_progress"}},
                        {"run": {**run, "attempt": 2, "latest_attempt": 2}}):
            self.refused("contradictory_receipt", world.decide, tampered(receipt, **changes))

    def test_stale_or_unknown_head(self) -> None:
        world = World(CPU)
        self.assertEqual(self.outcome(world, current_head="c" * 40), ("NO_DECISION", {"stale_head"}))
        self.assertEqual(self.outcome(world, current_head=None), ("NO_DECISION", {"head_freshness_unknown"}))

    def test_contract_must_match_the_workflow_bytes(self) -> None:
        world = World(CPU)
        for contract in (None, GOVERNANCE, {**CPU, "workflow": {**CPU["workflow"], "blob": "0" * 40}}):
            self.assertIn("contract_unknown", self.outcome(world, contract=contract)[1])
        lane = [{**CI["called"][0], "blob": "0" * 40}, *CI["called"][1:]]
        self.assertIn("contract_unknown", self.outcome(World(CI), contract={**CI, "called": lane})[1])

    def test_pull_request_lanes_need_a_plan(self) -> None:
        world = World(CI, "pull_request")
        world.attempts.clear()
        world.attempt(**{"kernel / os-kernel": "skipped"})
        self.assertIn("job_skip_unexplained", self.outcome(world)[1])
        self.assertEqual(self.outcome(world, lanes={"kernel": False})[0], "PASS")
        self.assertIn("job_unexpected", self.outcome(world, lanes={"kernel": True})[1])

    def test_same_expectation_rule_as_the_adapters(self) -> None:
        for contract in (*core.CONTRACTS.values(), *os_adapter.CONTRACTS.values()):
            for job in contract["jobs"]:
                for event in ("push", "pull_request", "schedule", "workflow_dispatch", "issues"):
                    for lanes in (None, {"kernel": True}, {"kernel": False}):
                        self.assertEqual(expectation(job, event, lanes), core.expectation(job, event, lanes))


class Policy(Collected):
    def test_policy_is_known_only_when_seen_before_and_after(self) -> None:
        for snapshots in ([], policy("required-cpu", times=(AFTER,)), policy("required-cpu", times=(BEFORE,)),
                          policy("required-cpu", times=(BEFORE,)) + policy("other", times=(AFTER,)),
                          policy("required-cpu")[::2]):
            found = policy_at(snapshots, START, END)
            self.assertEqual((found["at_run"], found["contexts"]), ("UNKNOWN", None))
            world = World(CPU)
            self.assertIn("policy_at_run_unknown", self.outcome(world, world.collect(snapshots)[0])[1])
        self.assertEqual(policy_at(policy("required-cpu"), START, END)["at_run"], "KNOWN")

    def test_unreadable_policy_is_not_an_empty_one(self) -> None:
        class Transport:
            def get(self, path: str, params: Any) -> Response:
                if path.endswith("protection"):
                    return Response(403, None)
                return Response(200, [{"type": "required_status_checks", "parameters": {
                    "required_status_checks": [{"context": "ci-summary", "integration_id": 1}]}}])

        found = observe_policy(Transport(), "FZKML/fzkml-os", "main", AFTER)
        self.assertEqual([(item.source, item.contexts) for item in found],
                         [("rulesets", (("ci-summary", 1),))])

    def test_no_protection_is_an_answer_and_no_access_is_not(self) -> None:
        for message, sources in (("Branch not protected", ["branch_protection", "rulesets"]),
                                 ("Not Found", ["rulesets"])):
            transport = mock.Mock()
            transport.get.side_effect = lambda path, params, message=message: (
                Response(404, {"message": message}) if path.endswith("protection") else Response(200, []))
            found = observe_policy(transport, "FZKML/fzkml-os", "main", AFTER)
            self.assertEqual([(item.source, item.contexts) for item in found], [(name, ()) for name in sources])

    def test_policy_is_whole_or_absent(self) -> None:
        class Transport:
            protection: Any = {"required_status_checks": {"contexts": ["governance"]}}
            names = [f"check-{number}" for number in range(130)]

            def get(self, path: str, params: Any) -> Response:
                if path.endswith("protection"):
                    return Response(200, self.protection)
                size, page = int(params.get("per_page", 30)), int(params.get("page", 1))
                return Response(200, [{"type": "required_status_checks", "parameters": {
                    "required_status_checks": [{"context": name, "integration_id": 1}]}}
                    for name in self.names[(page - 1) * size:page * size]])

        found = observe_policy(Transport(), "FZKML/fzkml", "main", AFTER)
        self.assertEqual([(item.source, len(item.contexts)) for item in found], [("rulesets", 130)])
        Transport.protection = {"required_status_checks": {"checks": [{}]}}
        self.refused("malformed_metadata", observe_policy, Transport(), "FZKML/fzkml", "main", AFTER)


class ReadOnly(ContractTest):
    def test_only_metadata_endpoints(self) -> None:
        base = "repos/FZKML/fzkml"
        for path in ("actions/runs/1/logs", "actions/jobs/1/logs", "actions/artifacts/1/zip",
                     "actions/runs/1/rerun", "actions/workflows/1/dispatches", "contents/src/lib.rs",
                     "contents/.github/workflows/../../x.yml", "actions/runs/1\n", "secrets"):
            self.refused("endpoint_not_allowed", require_metadata, f"{base}/{path}")

    def test_live_transport_asks_one_host_and_follows_nothing(self) -> None:
        sent: list[tuple[str, Any]] = []
        answer = mock.Mock(status=200, headers={})
        body = [b'{"id": 1}']

        def exchange(url: str, headers: Any) -> Any:
            sent.append((url, headers))
            return answer, iter(body)

        transport = HttpsTransport("synthetic-token", exchange=exchange, limit=64)
        self.assertEqual(transport.get("repos/FZKML/fzkml", {"page": "1"}), Response(200, {"id": 1}))
        self.assertEqual(sent[0][0], "https://api.github.com/repos/FZKML/fzkml?page=1")
        self.assertEqual(sent[0][1]["Authorization"], "Bearer synthetic-token")
        for body in ([b"not json"], [], [b"[" * 60]):
            self.assertEqual(transport.get("repos/FZKML/fzkml", {}).status, 0)
        transport.limit = 1 << 20
        body = [b"[" * (1 << 20)]
        self.assertEqual(transport.get("repos/FZKML/fzkml", {}).status, 0)
        transport.limit = 64
        body = [b" " * 65]
        self.refused("too_large", transport.get, "repos/FZKML/fzkml", {})
        answer.status, answer.headers = 301, {"Location": "https://api.github.com/repositories/1"}
        count = len(sent) + 1
        self.refused("redirect_refused", transport.get, "repos/FZKML/fzkml", {})
        self.refused("endpoint_not_allowed", transport.get, "repos/FZKML/fzkml/actions/runs/1/logs", {})
        self.assertEqual(len(sent), count)

    def test_a_whole_collection_stays_in_the_allowlist(self) -> None:
        world = World(CI)
        world.collect()
        for path in world.requests:
            require_metadata(path)


class WithTheVerifier(Collected):
    """The real verifier and reviewer register of #24 and #6, with invented people."""

    def setUp(self) -> None:
        self.receipt = World(CPU).collect()[0]
        self.subject = {"repository": "github.com/fzkml/fzkml", "commit": COMMIT}
        self.world = VerdictWorld()
        self.addCleanup(self.world.close)
        # Invented: the real map has no entry for a product repository, so it refuses to review one.
        self.world.register.maps = {self.subject["repository"]: {"README.md": ["governance"]}}
        self.policy = self.world.set_policy(repository=self.subject["repository"])

    def judge(self, *named: Record, by: str = "tests_pass") -> tuple[Record, list[Record]]:
        """A verdict whose evidence for one requirement has these records as artifacts.

        In a world of its own: a second verdict on the same commit may not leave out evidence of the first.
        """
        self.setUp()
        files = {sha256(data): data for data in (*map(canonical, named), b"synthetic log")}
        log = sha256(b"synthetic log")
        evidence = [
            self.world.evidence(name, subject=self.subject, artifacts=[
                {"name": f"file-{index}", "digest": item, "bytes": len(files[item])}
                for index, item in enumerate(files) if item == log or name == by
            ]) for name in ("tests_pass", "schemas_closed")
        ]
        review = self.world.review_of(evidence, repository=self.subject["repository"], head_commit=COMMIT,
                                      paths=["README.md"])
        decision = self.world.judge(evidence, policy=self.policy, subject=self.subject, current_commit=COMMIT,
                                    artifacts=files, review=review,
                                    inventory=self.world.inventory(evidence, subject=self.subject))
        self.assertEqual(decision["envelope"]["decision"]["outcome"], "PASS")
        return decision, [item["record"] for item in evidence]

    def accepts(self, decision: Record, evidence: list[Record], receipt: Record | None = None,
                **changes: Any) -> bool:
        options = {"scope": "unit", "requirement": "tests_pass", "current_commit": COMMIT, "now": T1, **changes}
        acceptance = Verdict(self.world.verifier, decision, evidence, **options)
        outcome, reasons = self.outcome(World(CPU), receipt or self.receipt, acceptance=acceptance, created_at=options["now"])
        self.assertEqual(outcome == "PASS", "independent_acceptance_missing" not in reasons)
        return outcome == "PASS"

    def test_accepted_only_for_exactly_this_receipt_and_question(self) -> None:
        decision, evidence = self.judge(self.receipt)
        self.assertEqual(decision["envelope"]["decision"]["outcome"], "PASS")
        self.assertTrue(self.accepts(decision, evidence))
        other = World(CPU)
        other.attempt()
        for changes in (
            {"requirement": "schemas_closed"}, {"requirement": "unknown"}, {"scope": "other"},
            {"current_commit": "f" * 40}, {"now": LATER}, {"receipt": other.collect()[-1]},
        ):
            self.assertFalse(self.accepts(decision, evidence, **changes), changes)
        self.assertFalse(self.accepts(decision, []))
        self.assertFalse(self.accepts(tampered(decision, scope="unit2"), evidence))

    def decided(self, decision: Record, evidence: list[Record], now: str, created_at: str) -> Record:
        acceptance = Verdict(self.world.verifier, decision, evidence, scope="unit", requirement="tests_pass",
                             current_commit=COMMIT, now=now)
        return World(CPU).decide(self.receipt, acceptance=acceptance, created_at=created_at)

    def test_the_verdict_is_checked_at_the_time_of_the_decision(self) -> None:
        verdict, evidence = self.judge(self.receipt)
        for now, created_at in ((T1, LATER), (LATER, T1)):  # The first is an expired verdict, checked at an old time.
            found = self.decided(verdict, evidence, now, created_at)["envelope"]["decision"]
            self.assertEqual(found["outcome"], "NO_DECISION")
            self.assertLessEqual({"independent_acceptance_missing", "verdict_checked_at_another_time"}, set(found["reasons"]))
        # One second before the verdict was made, when the review behind it was already in force.
        made = datetime.strptime(verdict["envelope"]["created_at"], "%Y-%m-%dT%H:%M:%SZ")
        early = (made - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(self.decided(verdict, evidence, early, early)["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_a_decision_names_its_verdict(self) -> None:
        verdict, evidence = self.judge(self.receipt)
        accepted = self.decided(verdict, evidence, T1, T1)["envelope"]
        self.assertEqual(accepted["decision"]["outcome"], "PASS")
        self.assertEqual({item["role"]: item["digest"] for item in accepted["inputs"]}, {
            "receipt": self.receipt["envelope"]["digest"], "verdict": verdict["envelope"]["digest"],
            "verdict_evidence": evidence[0]["envelope"]["digest"]})
        ends = {"verdict_expired", "verdict_revoked"}
        self.assertLessEqual(ends, set(accepted["decision"]["invalidated_by"]))
        self.assertNotIn("verdict_not_named", accepted["decision"]["reasons"])
        # Nothing accepted, nothing named.
        denied = self.decided(verdict, [], T1, T1)["envelope"]
        self.assertEqual([item["role"] for item in denied["inputs"]], ["receipt"])
        self.assertFalse(ends & set(denied["decision"]["invalidated_by"]))
        other = World(CPU).decide(self.receipt, acceptance=Accepts(self.receipt))["envelope"]["decision"]
        self.assertIn("verdict_not_named", other["reasons"])

    def test_a_verdict_about_something_else(self) -> None:
        self.assertFalse(self.accepts(*self.judge()))
        other = World(CPU).decide(self.receipt)  # An intact record, but not a receipt.
        decision, evidence = self.judge(other)
        acceptance = Verdict(self.world.verifier, decision, evidence, scope="unit", requirement="tests_pass",
                             current_commit=COMMIT, now=T1)
        self.assertFalse(acceptance.accepts(other))
        self.assertFalse(self.accepts(*self.judge(self.receipt, by="schemas_closed")))
        # Evidence that names the receipt, but that this verdict did not use.
        _, named = self.judge(self.receipt)
        decision, _ = self.judge()
        self.assertFalse(self.accepts(decision, named))

    def test_a_receipt_of_another_repository_or_commit(self) -> None:
        other = {**self.receipt["payload"]["repository"], "name": "FZKML/fzkml-os"}
        for field, value in (("repository", other), ("commit", "f" * 40)):
            receipt = tampered(self.receipt, **{field: value})
            decision, evidence = self.judge(receipt)
            acceptance = Verdict(self.world.verifier, decision, evidence, scope="unit",
                                 requirement="tests_pass", current_commit=COMMIT, now=T1)
            self.assertEqual(decision["envelope"]["decision"]["outcome"], "PASS")
            self.assertFalse(acceptance.accepts(receipt), field)

    def test_records_altered_under_their_old_digest(self) -> None:
        decision, evidence = self.judge(self.receipt, by="schemas_closed")
        swapped = copy(decision)
        for item in swapped["payload"]["requirements"]:
            item["id"] = {"tests_pass": "schemas_closed", "schemas_closed": "tests_pass"}[item["id"]]
        self.assertFalse(self.accepts(swapped, evidence))
        forged = copy(evidence)
        for item in forged:
            item["payload"]["artifacts"] = evidence[1]["payload"]["artifacts"]
        self.assertFalse(self.accepts(decision, forged))

    def test_revocation_ends_acceptance(self) -> None:
        decision, evidence = self.judge(self.receipt)
        self.assertTrue(self.accepts(decision, evidence))
        self.world.store.revoke(sha256(canonical(self.receipt)))
        self.assertFalse(self.accepts(decision, evidence))


if __name__ == "__main__":
    unittest.main()
