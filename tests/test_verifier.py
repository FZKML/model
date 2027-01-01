"""The verifier: what each kind of evidence does and does not allow (#24)."""

import ast
import tempfile
from pathlib import Path
from typing import Any

import verifier
from fzkml_common import ContractError, Record, reference, sha256
from reviewer_support import EXPIRES, HEAD, IDS, NEXT, REPOSITORY
from support import ContractTest, copy, digest, reseal
from trust_boundary import Principal
from trust_support import LATER, T0, T1, T2
from verdict_support import EVIDENCE_POLICY, LOG, SUBJECT, YEAR, VerdictWorld
from verifier import Verifier


class Case(ContractTest):
    def setUp(self) -> None:
        self.world = VerdictWorld()
        self.addCleanup(self.world.close)

    def check(self, record: Record, outcome: str, *reasons: str) -> dict[str, Any]:
        decision = record["envelope"]["decision"]
        self.assertEqual(decision["outcome"], outcome, decision["reasons"])
        for reason in reasons:
            self.assertIn(reason, decision["reasons"])
        return record["payload"]


class Outcomes(Case):
    def test_everything_present_passes(self) -> None:
        record = self.world.judge()
        payload = self.check(record, "PASS")
        self.assertEqual(record["envelope"]["decision"]["reasons"], ["all_requirements_met"])
        self.assertEqual((payload["inventory"], payload["authority"]), ("COMPLETE", "NONE"))
        self.assertEqual(payload["valid_until"], EXPIRES)  # The reviewer's appointment ends first.
        self.world.verifier.require_pass(record, current_commit=HEAD, now=T1)
        roles = [item["role"] for item in record["envelope"]["inputs"]]
        self.assertEqual(roles, ["artifact", "evidence", "evidence", "inventory", "policy", "review_request"])
        self.assertIn(IDS["collector"], payload["parties"])

    def test_a_violation_fails_even_without_review(self) -> None:
        evidence = [self.world.evidence(conclusion="failure"), self.world.evidence("schemas_closed")]
        record = self.world.judge(evidence)
        self.check(record, "FAIL")
        self.assertEqual(record["envelope"]["decision"]["reasons"], ["requirement_violated"])
        payload = self.check(self.world.judge(evidence, review=None), "FAIL")
        self.assertEqual([item["status"] for item in payload["requirements"]], ["VIOLATED", "SATISFIED"])

    def test_one_violation_decides_even_if_another_requirement_is_open(self) -> None:
        self.check(self.world.judge([self.world.evidence(conclusion="failure")]), "FAIL", "evidence_absent")

    def test_an_open_requirement_is_not_blamed_on_the_review(self) -> None:
        reasons = self.world.judge([self.world.evidence()])["envelope"]["decision"]["reasons"]
        self.assertEqual(reasons, ["evidence_absent"])

    def test_a_violation_in_an_incomplete_inventory_is_shown_but_not_decided(self) -> None:
        evidence = [self.world.evidence(conclusion="failure"), self.world.evidence("schemas_closed")]
        record = self.world.judge(evidence, inventory=self.world.inventory(evidence, truncated=True))
        self.check(record, "NO_DECISION", "violation_observed", "inventory_truncated")

    def test_a_missing_requirement(self) -> None:
        payload = self.check(self.world.judge([self.world.evidence()]), "NO_DECISION", "evidence_absent")
        self.assertEqual(payload["requirements"][1]["status"], "UNRESOLVED")
        self.assertIsNone(payload["valid_until"])

    def test_nothing_at_all(self) -> None:
        self.check(self.world.judge([], inventory=None, review=None), "NO_DECISION", "inventory_missing", "evidence_absent")

    def test_validity_ends_with_the_shortest_input(self) -> None:
        short = [{"id": "tests_pass", "environment": "hosted", "max_age_seconds": 300}, {"id": "schemas_closed", **EVIDENCE_POLICY}]
        policy = self.world.set_policy(requirements=short)
        record = self.world.judge(policy=policy)
        self.assertEqual(self.check(record, "PASS")["valid_until"], T2)
        self.world.verifier.require_pass(record, current_commit=HEAD, now=T1)
        self.refused("verdict_expired", self.world.verifier.require_pass, record, current_commit=HEAD, now=T2)
        self.check(self.world.judge(policy=policy, now=T2), "NO_DECISION", "evidence_expired")


class Inventory(Case):
    def test_each_gap_blocks(self) -> None:
        page = {"index": 1, "digest": digest("1")}
        for reason, changes in {
            "inventory_page_missing": {"pages": [page]},
            "inventory_page_conflict": {"pages": [page, {"index": 1, "digest": digest("2")}, {"index": 2, "digest": digest("2")}]},
            "inventory_truncated": {"truncated": True},
            "inventory_count_mismatch": {"items_expected": 3},
            "inventory_subject_mismatch": {"subject": {**SUBJECT, "commit": NEXT}},
        }.items():
            with self.subTest(reason=reason):
                evidence = self.world.complete()
                record = self.world.judge(evidence, inventory=self.world.inventory(evidence, **changes))
                self.assertEqual(record["envelope"]["decision"]["reasons"], sorted({reason}))
                self.assertEqual(self.check(record, "NO_DECISION")["inventory"], "INCOMPLETE")

    def test_an_extra_page_is_not_ignored(self) -> None:
        evidence = self.world.complete()
        record = self.world.judge(evidence, inventory=self.world.inventory(evidence, pages_expected=1))
        self.check(record, "NO_DECISION", "inventory_page_missing")

    def test_listed_and_supplied_evidence_must_agree(self) -> None:
        evidence = self.world.complete()
        inventory = self.world.inventory(evidence)
        self.check(self.world.judge(evidence[:1], inventory=inventory), "NO_DECISION", "inventory_evidence_missing")
        inventory = self.world.inventory(evidence[:1])
        self.check(self.world.judge(evidence, inventory=inventory), "NO_DECISION", "inventory_evidence_unlisted")

    def test_another_scope_or_epoch(self) -> None:
        evidence = self.world.complete()
        inventory = self.world.inventory(evidence, scope="other")
        self.check(self.world.judge(evidence, inventory=inventory), "NO_DECISION", "inventory_subject_mismatch")

    def test_a_collector_must_be_authenticated(self) -> None:
        evidence = self.world.complete()
        inventory = self.world.inventory(evidence)
        inventory["auth"]["mac"] = "0" * 64
        self.check(self.world.judge(evidence, inventory=inventory), "NO_DECISION", "inventory_unauthenticated")


class Evidence(Case):
    def test_each_defect_blocks(self) -> None:
        log = {"name": "log", "digest": sha256(LOG), "bytes": len(LOG)}
        for reason, changes in {
            "evidence_subject_mismatch": {"subject": {**SUBJECT, "repository": "github.com/fzkml/other"}},
            "evidence_stale_revision": {"subject": {**SUBJECT, "commit": NEXT}},
            "evidence_scope_mismatch": {"scope": "other"},
            "evidence_from_future": {"observed_at": T2},
            "evidence_environment_mismatch": {"environment": "emulated"},
            "artifact_missing": {"artifacts": [{**log, "digest": digest("0")}]},
            "artifact_altered": {"artifacts": [{**log, "bytes": 1}]},
        }.items():
            with self.subTest(reason=reason):
                record = self.world.judge([*self.world.complete(), self.world.evidence(**changes)])
                self.assertEqual(self.check(record, "NO_DECISION", reason)["inventory"], "COMPLETE")

    def test_altered_bytes(self) -> None:
        for data in (LOG + b"!", LOG.replace(b"0", b"9")):  # The second has the same length.
            self.check(self.world.judge(artifacts={sha256(LOG): data}), "NO_DECISION", "artifact_altered")

    def test_an_altered_record(self) -> None:
        evidence = self.world.complete()
        changed = copy(evidence[0])
        changed["record"]["payload"]["conclusion"] = "failure"
        inventory = self.world.inventory(evidence)
        record = self.world.judge([changed, evidence[1]], inventory=inventory, review=None)
        self.check(record, "NO_DECISION", "evidence_digest_mismatch", "inventory_evidence_missing")

    def test_a_duplicate_counts_once(self) -> None:
        evidence = self.world.complete()
        payload = self.check(self.world.judge([*evidence, copy(evidence[0])]), "PASS", "evidence_duplicated")
        self.assertEqual(len(payload["requirements"][0]["evidence"]), 1)

    def test_a_retry_without_its_first_attempt_is_not_enough(self) -> None:
        other = self.world.evidence("schemas_closed")
        run = {"id": "run-x", "attempt": 2, "job": "checks"}
        self.check(self.world.judge([self.world.evidence(run=run), other]), "NO_DECISION", "attempt_missing")
        both = [self.world.evidence(run={**run, "attempt": 1}, state="skipped"), self.world.evidence(run=run)]
        self.assertNotIn("attempt_missing", self.world.judge([*both, other])["envelope"]["decision"]["reasons"])

    def test_one_job_missing_its_first_attempt_is_enough_to_stop(self) -> None:
        whole = self.world.evidence(run={"id": "run-x", "attempt": 1, "job": "checks"})
        partial = self.world.evidence(run={"id": "run-x", "attempt": 2, "job": "lint"})
        other = self.world.evidence("schemas_closed")
        self.check(self.world.judge([whole, partial, other]), "NO_DECISION", "attempt_missing")

    def test_a_canceled_run_needs_no_artifact(self) -> None:
        canceled = self.world.evidence(run={"id": "run-c", "attempt": 1, "job": "checks"}, state="canceled", conclusion="none", artifacts=[])
        self.check(self.world.judge([canceled, *self.world.complete()]), "PASS", "run_not_counted")

    def test_a_result_needs_something_to_check(self) -> None:
        self.check(self.world.judge([self.world.evidence(artifacts=[]), self.world.evidence("schemas_closed")]), "NO_DECISION", "artifact_missing")

    def test_a_very_old_date_is_old(self) -> None:
        old = self.world.evidence(observed_at="0003-01-01T00:00:00Z")
        self.check(self.world.judge([old, self.world.evidence("schemas_closed")]), "NO_DECISION", "evidence_expired")

    def test_two_receipts_for_one_run_conflict(self) -> None:
        for conclusion in ("failure", "success"):
            with self.subTest(conclusion=conclusion):
                other = self.world.evidence(by="second", conclusion=conclusion)
                record = self.world.judge([*self.world.complete(), other])
                self.check(record, "NO_DECISION", "evidence_conflicting")

    def test_a_conflict_in_one_run_of_several(self) -> None:
        run = {"id": "run-other", "attempt": 1, "job": "checks"}
        evidence = [*self.world.complete(), self.world.evidence(by="second"), self.world.evidence(run=run)]
        self.check(self.world.judge(evidence), "NO_DECISION", "evidence_conflicting")

    def test_each_requirement_keeps_its_own_environment_and_age(self) -> None:
        policy = self.world.set_policy(requirements=[
            {"id": "tests_pass", **EVIDENCE_POLICY}, {"id": "boots", "environment": "physical", "max_age_seconds": 61}])
        evidence = [self.world.evidence(), self.world.evidence("boots", environment="physical")]
        self.check(self.world.judge(evidence, policy=policy), "PASS")

    def test_evidence_observed_this_second(self) -> None:
        evidence = [self.world.evidence(observed_at=T1), self.world.evidence("schemas_closed")]
        self.check(self.world.judge(evidence), "PASS")

    def test_a_retry_does_not_erase_a_failure(self) -> None:
        run = {"id": "run-tests_pass", "attempt": 2, "job": "checks"}
        evidence = [
            self.world.evidence(conclusion="failure"), self.world.evidence("schemas_closed"), self.world.evidence(run=run),
        ]
        self.check(self.world.judge(evidence), "NO_DECISION", "attempts_disagree")

    def test_unfinished_runs_show_nothing(self) -> None:
        for state in ("canceled", "skipped", "timed_out", "in_progress"):
            with self.subTest(state=state):
                evidence = [self.world.evidence(state=state), self.world.evidence("schemas_closed")]
                self.check(self.world.judge(evidence), "NO_DECISION", "evidence_inconclusive")

    def test_a_canceled_run_beside_a_finished_one(self) -> None:
        run = {"id": "run-tests_pass", "attempt": 2, "job": "checks"}
        for state, outcome, reason in (
            ("canceled", "PASS", "run_not_counted"), ("skipped", "PASS", "run_not_counted"),
            ("timed_out", "NO_DECISION", "evidence_inconclusive"), ("in_progress", "NO_DECISION", "evidence_inconclusive"),
        ):
            with self.subTest(state=state):
                self.setUp()  # Each case is its own history.
                evidence = [*self.world.complete(), self.world.evidence(state=state, conclusion="none", run=run)]
                self.check(self.world.judge(evidence), outcome, reason)

    def test_unrequired_evidence_is_noted(self) -> None:
        evidence = [*self.world.complete(), self.world.evidence("style", conclusion="failure")]
        self.check(self.world.judge(evidence), "PASS", "evidence_not_required")

    def test_a_hosted_result_is_not_board_evidence(self) -> None:
        board = [{"id": "boots", "environment": "physical", "max_age_seconds": YEAR}]
        policy = self.world.set_policy(requirements=board)
        self.check(self.world.judge([self.world.evidence("boots")], policy=policy), "NO_DECISION", "evidence_environment_mismatch")
        self.check(self.world.judge([self.world.evidence("boots", environment="physical")], policy=policy), "PASS")

    def test_evidence_from_an_earlier_epoch(self) -> None:
        evidence = self.world.complete()
        inventory = self.world.inventory(evidence)
        self.world.store.advance_epoch(self.world.ledger, "rules_changed")
        policy = self.world.set_policy()
        record = self.world.judge(evidence, policy=policy, inventory=inventory)
        self.check(record, "NO_DECISION", "evidence_stale_policy_epoch", "inventory_stale_policy_epoch")


class Separation(Case):
    def test_a_verifier_holds_no_other_role(self) -> None:
        for name in ("reviewer", "owner", "producer", "collector"):
            with self.subTest(name=name):
                self.refused("verifier_not_separate", Verifier, self.world.authority, self.world.register, IDS[name])

    def test_a_verifier_shares_no_controller_with_the_evidence(self) -> None:
        twin = Verifier(self.world.authority, self.world.register, IDS["twin"])
        self.check(self.world.judge(verifier=twin), "NO_DECISION", "identity_not_separate")

    def test_a_verifiers_historical_evidence_affiliation_blocks_a_new_verdict(self) -> None:
        world = self.world
        world.store.remember_controller(world.verifier.principal.id, world.authority.principal(IDS["producer"]).controller)
        self.check(world.judge(), "NO_DECISION", "identity_not_separate")

    def test_a_verifier_shares_no_controller_with_the_reviewer(self) -> None:
        kin = Verifier(self.world.authority, self.world.register, IDS["kin"])
        payload = self.check(self.world.judge(verifier=kin), "NO_DECISION", "acceptance_not_obtained")
        self.assertIn("review_not_separate", payload["acceptance"]["reasons"])

    def approve_as(self, who: str, evidence: list[Any], authors: list[str]) -> str:
        """Someone reviews a change that none of their own side wrote."""
        world = self.world
        digests = sorted(item["record"]["envelope"]["digest"] for item in evidence)
        world.register.appoint(world.appointment(who), T0)
        request = world.register.request(world.request(evidence=digests, authors=authors), T0)
        world.register.decide(world.decision(who, evidence=digests), T1)
        return str(request["envelope"]["subject"]["id"])

    def test_whoever_made_or_collected_the_evidence_does_not_accept_it(self) -> None:
        world = self.world
        world.authority.enroll(Principal("ci:apart", "execution", frozenset({"evidence_producer"}), "org-x", LATER),
                               "apart", b"apart".ljust(32, b"-"), LATER)
        world.authority.enroll(Principal("ci:gather", "execution", frozenset({"evidence_collector"}), "org-y", LATER),
                               "gather", b"gather".ljust(32, b"-"), LATER)
        IDS.update(apart="ci:apart", gather="ci:gather")
        # The reviewer is on org-w's side, and so is a producer or the collector. The author is not.
        for producer, collector, separate in (
            ("producer", "gather", False), ("apart", "collector", False), ("apart", "gather", True),
        ):
            with self.subTest(producer=producer, collector=collector):
                world.store.advance_epoch(world.ledger, "rules_changed")
                policy = world.set_policy()
                evidence = [world.evidence(name, by=producer) for name in ("tests_pass", "schemas_closed")]
                review = self.approve_as("same_author", evidence, [IDS["deputy"]])
                record = world.judge(evidence, policy=policy, review=review, inventory=world.inventory(evidence, by=collector))
                payload = self.check(record, "PASS" if separate else "NO_DECISION")
                self.assertEqual("review_not_separate" in payload["acceptance"]["reasons"], not separate)
                self.assertEqual(payload["acceptance"]["outcome"], "PASS" if separate else "NO_DECISION")

    def test_a_reader_sees_who_holds_two_roles(self) -> None:
        payload = self.check(self.world.judge(), "PASS")
        self.assertEqual(payload["shared_control"], [["author", "collector"], ["author", "producer"], ["collector", "producer"]])
        payload = self.check(self.world.judge(review=None), "NO_DECISION")
        self.assertEqual(payload["shared_control"], [["collector", "producer"]])

    def test_producer_and_collector_are_different_people(self) -> None:
        evidence = [self.world.evidence(by="both"), self.world.evidence("schemas_closed")]
        inventory = self.world.inventory(evidence, by="both")
        self.check(self.world.judge(evidence, inventory=inventory), "NO_DECISION", "identity_not_separate")

    def test_a_verifier_works_from_governance_and_for_a_limited_time(self) -> None:
        enroll = self.world.authority.enroll
        role = frozenset({"verifier"})
        enroll(Principal("worker:verifier", "execution", role, "org-v", LATER), "v1", b"1" * 32, LATER)
        enroll(Principal("governance:brief", "governance", role, "org-v", T1), "v2", b"2" * 32, LATER)
        self.refused("verifier_not_separate", Verifier, self.world.authority, self.world.register, "worker:verifier")
        brief = Verifier(self.world.authority, self.world.register, "governance:brief")
        self.check(self.world.judge(verifier=brief), "NO_DECISION", "verifier_not_authorized")
        enroll(Principal("governance:month", "governance", role, "org-v", T2), "v3", b"3" * 32, LATER)
        month = Verifier(self.world.authority, self.world.register, "governance:month")
        self.assertEqual(self.check(self.world.judge(verifier=month), "PASS")["valid_until"], T2)

    def test_a_revoked_verifier_decides_nothing(self) -> None:
        self.world.store.revoke(IDS["verifier"])
        self.check(self.world.judge(), "NO_DECISION", "verifier_not_authorized")

    def test_deciding_writes_nothing_but_the_decision(self) -> None:
        evidence = self.world.complete()
        inventory, review = self.world.inventory(evidence), self.world.review_of(evidence)

        def state() -> list[Any]:
            tables = ("facts", "epochs", "reviewer_auth", "records WHERE kind != 'verdict.decision'")
            return [self.world.store.db.execute(f"SELECT * FROM {table}").fetchall() for table in tables]

        before, product = state(), self.world.ledger.db.execute("SELECT count(*) FROM records").fetchone()
        self.world.judge(evidence, inventory=inventory, review=review)
        self.assertEqual(state(), before)
        self.assertEqual(self.world.ledger.db.execute("SELECT count(*) FROM records").fetchone(), product)

    def test_the_code_has_no_route_to_other_powers(self) -> None:
        source = Path(verifier.__file__).parent
        allowed = {"collections.abc", "datetime", "typing", "fzkml_common", "reviewer", "trust_boundary", "verifier"}
        writes = {
            "advance_epoch", "raise_epoch", "revoke", "mark_revoked", "spend", "stop", "mark_stopped", "mark_resumed",
            "appoint", "decide", "qualify", "request", "resolve", "report_conflict", "enroll", "sign", "execute",
        }
        for path in source.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, allowed)
                elif isinstance(node, ast.Import):
                    self.fail("unexpected import")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    self.assertNotIn(node.func.attr, writes)


class Acceptance(Case):
    def test_without_review(self) -> None:
        payload = self.check(self.world.judge(review=None), "NO_DECISION", "acceptance_not_obtained")
        self.assertEqual(payload["acceptance"]["reasons"], ["review_missing"])
        self.check(self.world.judge(review="synthetic:review:9"), "NO_DECISION", "acceptance_not_obtained")

    def test_a_rejection_or_abstention_is_not_acceptance(self) -> None:
        for outcome in ("FAIL", "NO_DECISION"):
            with self.subTest(outcome=outcome):
                evidence = self.world.complete()
                review = self.world.review_of(evidence, outcome=outcome)
                self.check(self.world.judge(evidence, review=review), "NO_DECISION", "acceptance_not_obtained")

    def test_the_review_must_match(self) -> None:
        for reason, changes in {
            "review_subject_mismatch": {"head_commit": NEXT},
            "review_scope_mismatch": {"paths": ["docs/x.md"], "domains": ["software"]},
        }.items():
            with self.subTest(reason=reason):
                world = VerdictWorld()
                self.addCleanup(world.close)
                world.register.appoint(world.appointment("reviewer", ("governance", "software")), T0)
                evidence = world.complete()
                digests = sorted(item["record"]["envelope"]["digest"] for item in evidence)
                review = world.register.request(world.request(evidence=digests, **changes), T0)["envelope"]["subject"]["id"]
                domains = changes.get("domains", ["governance"])
                world.register.decide(world.decision(evidence=digests, domains=domains), T1)
                self.assertEqual(world.register.assess(review, T1).outcome, "PASS")
                payload = self.check(world.judge(evidence, review=review), "NO_DECISION")
                self.assertIn(reason, payload["acceptance"]["reasons"])

    def test_the_reviewer_must_have_seen_this_evidence(self) -> None:
        review = self.world.review_of(self.world.complete()[:1])
        payload = self.check(self.world.judge(review=review), "NO_DECISION")
        self.assertIn("review_evidence_mismatch", payload["acceptance"]["reasons"])


class LeftOut(Case):
    """Asking again without a failure does not make it go away."""

    def setUp(self) -> None:
        super().setUp()
        self.good = self.world.evidence("schemas_closed")
        self.bad = self.world.evidence(conclusion="failure", by="second")
        self.rerun = self.world.evidence(run={"id": "run-again", "attempt": 1, "job": "checks"})
        self.check(self.world.judge([self.bad, self.good]), "FAIL")

    def test_a_failure_cannot_be_left_out(self) -> None:
        for _ in range(2):  # The gap does not become normal by being repeated.
            payload = self.check(self.world.judge([self.rerun, self.good]), "NO_DECISION", "inventory_evidence_dropped")
            self.assertEqual(payload["inventory"], "INCOMPLETE")
        self.check(self.world.judge([self.bad, self.rerun, self.good]), "NO_DECISION", "attempts_disagree")

    def test_listed_but_not_supplied_is_the_older_reason(self) -> None:
        inventory = self.world.inventory([self.bad, self.rerun, self.good])
        reasons = self.world.judge([self.rerun, self.good], inventory=inventory)["envelope"]["decision"]["reasons"]
        self.assertIn("inventory_evidence_missing", reasons)
        self.assertNotIn("inventory_evidence_dropped", reasons)

    def test_withdrawn_evidence_may_go(self) -> None:
        for gone in (self.bad["record"]["envelope"]["digest"], IDS["second"], "key:second"):
            with self.subTest(gone=gone):
                self.setUp()
                self.world.store.revoke(gone)
                self.check(self.world.judge([self.rerun, self.good]), "PASS")

    def test_evidence_may_go_exactly_when_it_is_too_old(self) -> None:
        self.setUp()
        short = [{"id": name, "environment": "hosted", "max_age_seconds": 300} for name in ("tests_pass", "schemas_closed")]
        policy = self.world.set_policy(requirements=short)
        new = [self.world.evidence(name, observed_at=T1, run={"id": f"new-{name}", "attempt": 1, "job": "checks"})
               for name in ("tests_pass", "schemas_closed")]
        self.check(self.world.judge(new, policy=policy, now="2030-01-01T00:04:59Z"), "NO_DECISION", "inventory_evidence_dropped")
        self.check(self.world.judge(new, policy=policy, now=T2), "PASS")

    def test_a_requirement_the_policy_no_longer_has(self) -> None:
        policy = self.world.set_policy(requirements=[{"id": "schemas_closed", **EVIDENCE_POLICY}])
        self.check(self.world.judge([self.good], policy=policy), "PASS")

    def test_another_commit_or_epoch_starts_afresh(self) -> None:
        self.world.store.advance_epoch(self.world.ledger, "rules_changed")
        policy = self.world.set_policy()
        fresh = [self.world.evidence("schemas_closed"), self.world.evidence(run={"id": "run-again", "attempt": 1, "job": "checks"})]
        self.check(self.world.judge(fresh, policy=policy), "PASS")

    def test_a_decision_in_the_old_format_is_remembered_too(self) -> None:
        records = self.world.store.records
        old = copy(records.history("verdict.decision")[0])
        old["payload"]["schema_version"] = "1.0.0"
        for name in ("evidence", "shared_control", "collector"):
            del old["payload"][name]
        self.setUp()
        fresh = VerdictWorld()
        self.addCleanup(fresh.close)
        fresh.store.records.append(reseal(old))
        self.check(fresh.judge([self.rerun, self.good]), "NO_DECISION", "inventory_evidence_dropped")


class Policy(Case):
    def test_a_policy_must_be_genuine_and_in_force(self) -> None:
        old = self.world.policy
        self.world.set_policy(review_domains=["governance", "privacy"])
        self.refused("policy_not_in_force", self.world.judge, policy=old)
        unregistered = self.world.tell(
            "owner", "verdict.policy", "policy_owner", "synthetic:policy:other", old["record"]["payload"])
        self.refused("policy_not_in_force", self.world.judge, policy=unregistered)
        forged = copy(old)
        forged["auth"]["key_id"] = "verifier"
        self.refused("unauthenticated", self.world.judge, policy=forged)

    def test_a_policy_outside_its_period_or_scope(self) -> None:
        self.refused("policy_expired", self.world.judge, policy=self.world.set_policy(not_before=T2))
        self.check(self.world.judge(policy=self.world.set_policy(not_before=T1)), "PASS")
        self.refused("policy_expired", self.world.judge, policy=self.world.set_policy(expires_at=T1))
        twice = [{"id": "tests_pass", **EVIDENCE_POLICY}, {"id": "tests_pass", "environment": "hosted", "max_age_seconds": 1}]
        self.refused("duplicate_requirement", self.world.judge, policy=self.world.set_policy(requirements=twice))
        self.refused("subject_out_of_scope", self.world.judge, policy=self.world.set_policy(repository="github.com/fzkml/other"))

    def test_a_policy_from_an_earlier_epoch(self) -> None:
        self.world.store.advance_epoch(self.world.ledger, "rules_changed")
        self.refused("stale_policy_epoch", self.world.judge)

    def test_an_owner_outside_governance(self) -> None:
        self.world.authority.enroll(
            Principal("worker:owner", "execution", frozenset({"policy_owner"}), "org-e", LATER),
            "outsider", b"outsider".ljust(32, b"-"), LATER)
        IDS["outsider"] = "worker:owner"
        payload = self.world.policy["record"]["payload"]
        policy = self.world.tell("outsider", "verdict.policy", "policy_owner", "synthetic:policy:x", payload)
        self.refused("policy_outside_governance", self.world.judge, policy=policy)


class Use(Case):
    def setUp(self) -> None:
        super().setUp()
        self.record = self.world.judge()

    def unusable(self, code: str, record: Record | None = None, **changes: Any) -> None:
        options = {"current_commit": HEAD, "now": T1, **changes}
        self.refused(code, self.world.verifier.require_pass, record or self.record, **options)

    def test_a_new_commit(self) -> None:
        self.unusable("subject_superseded", current_commit=NEXT)
        self.check(self.world.judge(current_commit=NEXT), "NO_DECISION", "subject_superseded")

    def test_a_verdict_issuer_remains_separate_when_another_verifier_reads_it(self) -> None:
        world = self.world
        reader = Principal("governance:outsider", "governance", frozenset({"verifier"}), "org-outsider", LATER)
        world.authority.enroll(reader, "outsider", b"v" * 32, LATER)
        another = Verifier(world.authority, world.register, reader.id)
        another.require_pass(self.record, current_commit=HEAD, now=T1)
        world.store.remember_controller(world.verifier.principal.id, world.authority.principal(IDS["producer"]).controller)
        self.refused("identity_not_separate", another.require_pass, self.record, current_commit=HEAD, now=T1)

    def test_a_verdict_issuer_remains_separate_from_the_counted_reviewer(self) -> None:
        world = self.world
        world.store.remember_controller(world.verifier.principal.id, world.authority.principal(IDS["reviewer"]).controller)
        self.unusable("acceptance_withdrawn")

    def test_a_later_decision_replaces_it_and_both_are_kept(self) -> None:
        second = self.world.judge(review=None)
        self.unusable("stale_revision")
        self.unusable("not_passed", second)
        self.assertEqual(second["envelope"]["revision"], 2)
        self.assertIsNotNone(self.world.store.records.get(self.record["envelope"]["digest"]))

    def test_a_new_verdict_may_replace_a_revoked_one(self) -> None:
        old = self.world.judge()
        self.world.store.revoke(old["envelope"]["digest"])
        new = self.world.judge(artifacts={sha256(LOG): LOG, sha256(b"more"): b"more"}, now=T2)
        self.assertNotEqual(new["envelope"]["digest"], old["envelope"]["digest"])
        self.world.verifier.require_pass(new, current_commit=HEAD, now=T2)

    def test_a_revoked_key_or_policy_owner_ends_the_verdict(self) -> None:
        for gone in ("key:producer", "key:collector", "key:owner"):
            with self.subTest(gone=gone):
                world = VerdictWorld()
                record = world.judge()
                world.store.revoke(gone)
                self.refused("revoked", world.verifier.require_pass, record, current_commit=HEAD, now=T1)
                world.close()
        policy = {key: value for key, value in self.world.policy["record"]["payload"].items() if key != "schema_version"}
        other = self.world.tell("deputy", "verdict.policy", "policy_owner", "synthetic:policy:unit", policy)
        self.world.store.records.append(other["record"])
        record = self.world.judge(policy=other)
        self.world.store.revoke(IDS["deputy"])
        self.refused("revoked", self.world.verifier.require_pass, record, current_commit=HEAD, now=T1)

    def test_a_review_that_moved_to_another_change_no_longer_accepts_this_one(self) -> None:
        record = self.world.judge()
        other = [digest("9")]
        self.world.register.request(self.world.request(evidence=other, head_commit=NEXT, diff_digest=digest("8")), T0)
        self.world.register.decide(self.world.decision(evidence=other), T1)
        self.refused("acceptance_withdrawn", self.world.verifier.require_pass, record, current_commit=HEAD, now=T1)

    def test_a_reviewer_from_the_verifiers_side_who_joins_later_ends_acceptance(self) -> None:
        world = self.world
        near = Principal("reviewer:near", "governance", frozenset({"reviewer"}), "org-v", LATER)
        world.authority.enroll(near, "near", b"n" * 32, LATER)
        IDS["near"] = near.id
        record = world.judge()
        world.register.appoint(world.appointment("near"), T0)
        read = world.store.records.head("reviewer.request", "synthetic:review:1")["payload"]["evidence"]
        world.register.decide(world.decision("near", evidence=read), T1)
        self.refused("acceptance_withdrawn", world.verifier.require_pass, record, current_commit=HEAD, now=T1)

    def test_a_reviewer_from_the_producers_side_who_joins_later_ends_acceptance(self) -> None:
        world = VerdictWorld()
        self.addCleanup(world.close)
        near = Principal("reviewer:nearer", "governance", frozenset({"reviewer"}), "org-z", LATER)
        world.authority.enroll(near, "nearer", b"m" * 32, LATER)
        world.authority.enroll(Principal("ci:lab", "execution", frozenset({"evidence_producer"}), "org-z", LATER),
                               "lab", b"l" * 32, LATER)
        IDS.update(nearer=near.id, lab="ci:lab")
        record = world.judge([world.evidence(name, by="lab") for name in ("tests_pass", "schemas_closed")])
        world.verifier.require_pass(record, current_commit=HEAD, now=T1)
        world.register.appoint(world.appointment("nearer"), T0)
        read = world.store.records.head("reviewer.request", "synthetic:review:1")["payload"]["evidence"]
        world.register.decide(world.decision("nearer", evidence=read), T1)
        self.refused("acceptance_withdrawn", world.verifier.require_pass, record, current_commit=HEAD, now=T1)

    def test_a_verdict_in_the_old_format_still_stands(self) -> None:
        old = copy(self.record)
        old["payload"]["schema_version"] = "1.0.0"
        for name in ("evidence", "shared_control", "collector"):
            del old["payload"][name]
        old["envelope"]["inputs"].append(reference("supersedes", self.record))
        old["envelope"]["revision"] = 2
        self.world.store.records.append(reseal(old))
        self.world.verifier.require_pass(old, current_commit=HEAD, now=T1)
        # It does not say who produced, so a reviewer on any named side ends it.
        self.world.store.remember_controller(IDS["producer"], "org-c")
        self.unusable("acceptance_withdrawn", old)

    def test_a_withdrawn_artifact_stops_new_and_old_decisions(self) -> None:
        log, gone = sha256(LOG), set()

        def standing(digest: str, now: str) -> None:
            if digest in gone:
                raise ContractError("stale_context")

        world = self.world
        watching = Verifier(world.authority, world.register, IDS["verifier"], standing)
        for withdraw in (gone.add, world.store.revoke):
            gone.clear()
            record = world.judge(verifier=watching)
            watching.require_pass(record, current_commit=HEAD, now=T1)
            withdraw(log)
            self.refused("artifact_withdrawn", watching.require_pass, record, current_commit=HEAD, now=T1)
            decision = world.judge(verifier=watching)["envelope"]["decision"]
            self.assertEqual(decision["outcome"], "NO_DECISION")
            self.assertIn("artifact_withdrawn", decision["reasons"])

    def test_withdrawn_evidence_producer_or_review(self) -> None:
        evidence = [item["digest"] for item in self.record["envelope"]["inputs"] if item["role"] == "evidence"]
        own = self.record["envelope"]["digest"]
        for item, code in ((own, "revoked"), (evidence[0], "revoked"), (IDS["producer"], "revoked"), (IDS["reviewer"], "acceptance_withdrawn")):
            with self.subTest(item=item):
                world = VerdictWorld()
                self.addCleanup(world.close)
                record = world.judge()
                world.store.revoke(item)
                self.refused(code, world.verifier.require_pass, record, current_commit=HEAD, now=T1)

    def test_a_stop_a_new_epoch_and_a_new_policy(self) -> None:
        self.world.store.stop("synthetic:incident:1")
        self.unusable("stopped")
        self.check(self.world.judge(), "NO_DECISION", "stopped")
        world = VerdictWorld()
        self.addCleanup(world.close)
        record = world.judge()
        world.set_policy(review_domains=["governance", "privacy"])
        self.refused("policy_not_in_force", world.verifier.require_pass, record, current_commit=HEAD, now=T1)
        world.store.advance_epoch(world.ledger, "rules_changed")
        self.refused("stale_policy_epoch", world.verifier.require_pass, record, current_commit=HEAD, now=T1)

    def test_an_old_product_ledger_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            store = str(Path(folder) / "governance.db")
            world = VerdictWorld(store)
            passed = world.judge()
            world.judge(review=None)
            world.close()
            again = VerdictWorld.__new__(VerdictWorld)
            super(VerdictWorld, again).__init__(store)  # A new, empty product ledger.
            self.addCleanup(again.close)
            self.assertEqual(again.store.records.head("verdict.decision", passed["envelope"]["subject"]["id"])[
                "envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_deciding_inside_a_callers_transaction_is_refused(self) -> None:
        with self.world.store.transaction():
            self.refused("inside_transaction", self.world.verifier.decide, self.world.policy, SUBJECT, current_commit=HEAD,
                         inventory=None, evidence=[], artifacts={}, review=None, now=T1)

    def test_another_kind_of_record_is_not_a_verdict(self) -> None:
        for kind in ("reviewer.request", "verdict.policy"):
            subject = {"reviewer.request": "synthetic:review:1", "verdict.policy": "synthetic:policy:unit"}[kind]
            self.unusable("not_passed", self.world.store.records.head(kind, subject))

    def test_a_passed_review_is_not_a_verdict(self) -> None:
        review = self.world.register.qualify("synthetic:review:1", T1)
        self.assertEqual(review["envelope"]["decision"]["outcome"], "PASS")
        self.unusable("not_passed", review)

    def test_scope(self) -> None:
        self.assertEqual(self.record["payload"]["subject"], {"repository": REPOSITORY, "commit": HEAD})
        self.assertEqual(self.record["envelope"]["created_at"], T1)
        self.assertGreater(T1, T0)
