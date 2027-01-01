"""Reviewer register: who may approve what, and when an approval stops counting (#6)."""

import re
import tempfile
from pathlib import Path

from fzkml_common import verify
from reviewer import DOMAINS, evidence_subject, required_domains
from reviewer.domains import REPOSITORIES
from reviewer_support import EVIDENCE, EXPIRES, HEAD, IDS, NEXT, REPOSITORY, REVIEW, ReviewWorld
from support import ContractTest, copy, digest, reseal
from trust_boundary import Principal
from trust_support import LATER, T0, T1

AFTER = "2030-06-01T00:00:01Z"


class Case(ContractTest):
    def setUp(self) -> None:
        self.world = ReviewWorld()
        self.addCleanup(self.world.close)
        self.register = self.world.register

    def judged(self, outcome: str, *reasons: str, now: str = T1) -> dict:
        found = self.register.assess(REVIEW, now)
        self.assertEqual(found.outcome, outcome, found.reasons)
        for reason in reasons:
            self.assertIn(reason, found.reasons)
        return found.payload


class Appointments(Case):
    def test_a_past_affiliation_with_the_appointer_invalidates_an_appointment(self) -> None:
        self.register.appoint(self.world.appointment("reviewer"), T0)
        controller = self.world.authority.principal(IDS["owner"]).controller
        self.world.store.remember_controller(IDS["reviewer"], controller)
        self.assertFalse(self.register.qualified(IDS["reviewer"], "governance", T1))
        self.refused("self_appointment", self.register.appoint, self.world.appointment("reviewer"), T1)

    def test_nobody_qualifies_by_default(self) -> None:
        self.register.request(self.world.request(), T0)
        self.judged("NO_DECISION", "domain_uncovered")
        self.refused("not_appointed", self.register.decide, self.world.decision(), T1)
        roles = self.register.status(T0)["payload"]["roles"]
        self.assertEqual({item["status"] for item in roles}, {"UNFILLED"})
        self.assertEqual({item["domain"] for item in roles}, DOMAINS)

    def test_only_a_policy_owner_appoints(self) -> None:
        self.refused("actor_mismatch", self.register.appoint, self.world.authority.sign(
            "reviewer", self.world.appointment("reviewer")["record"]), T0)
        self.refused("role_not_held", self.register.appoint, self.world.appointment("reviewer", by="reviewer"), T0)

    def test_nobody_appoints_their_own_side(self) -> None:
        # The deputy and the coordinator share a controller.
        self.refused("self_appointment", self.register.appoint, self.world.appointment("coordinator", by="deputy"), T0)

    def test_an_ai_system_is_never_an_independent_reviewer(self) -> None:
        for capacity in ("independent", "maintainer"):
            self.refused("capacity_not_allowed", self.register.appoint, self.world.appointment(
                "assistant", nature="ai_system", capacity=capacity), T0)
        self.refused("capacity_not_allowed", self.register.appoint, self.world.appointment(
            "assistant", capacity="assistant"), T0)

    def test_competence_is_needed_for_every_domain(self) -> None:
        self.refused("competence_not_shown", self.register.appoint, self.world.appointment(
            "reviewer", ("governance", "privacy"), competence=[
                {"domain": "governance", "kind": "credential", "digest": digest("c")}]), T0)
        self.refused("unknown_domain", self.register.appoint, self.world.appointment("reviewer", ("alchemy",)), T0)

    def test_malformed_appointments(self) -> None:
        statement = self.world.tell("owner", "reviewer.appointment", "policy_owner", "reviewer:appointment:someone",
                                    self.world.appointment("reviewer")["record"]["payload"])
        self.refused("subject_mismatch", self.register.appoint, statement, T0)
        for end in (T0, "2029-01-01T00:00:00Z"):
            self.refused("invalid_period", self.register.appoint, self.world.appointment("reviewer", expires_at=end), T0)
        # A lawful subset of the known domains is fine, and so is all of them.
        self.register.appoint(self.world.appointment("reviewer", tuple(sorted(DOMAINS))), T0)

    def test_an_owner_outside_governance_is_refused(self) -> None:
        self.world.authority.enroll(
            Principal("worker:owner", "execution", frozenset({"policy_owner"}), "org-e", LATER),
            "outsider", b"outsider".ljust(32, b"-"), LATER)
        record = copy(self.world.appointment("reviewer")["record"])
        record["envelope"]["actor"]["id"] = "worker:owner"
        self.refused("speaker_outside_governance", self.register.appoint,
                     self.world.authority.sign("outsider", reseal(record)), T0)

    def test_the_appointed_period_is_half_open(self) -> None:
        self.register.appoint(self.world.appointment("reviewer", not_before=T1), T0)
        for now, expected in ((T0, False), (T1, True), (EXPIRES, False)):
            self.assertEqual(self.register.qualified(IDS["reviewer"], "governance", now), expected, now)

    def test_a_person_whose_enrolment_ended_or_was_revoked(self) -> None:
        person = Principal("reviewer:brief", "governance", frozenset({"reviewer"}), "org-f", T1)
        self.world.authority.enroll(person, "brief", b"brief".ljust(32, b"-"), LATER)
        payload = {**self.world.appointment("reviewer")["record"]["payload"], "reviewer": person.id}
        self.register.appoint(self.world.tell(
            "owner", "reviewer.appointment", "policy_owner", f"reviewer:appointment:{person.id}", payload), T0)
        self.assertTrue(self.register.qualified(person.id, "governance", T0))
        self.assertFalse(self.register.qualified(person.id, "governance", T1))
        self.world.store.revoke(person.id)
        self.assertFalse(self.register.qualified(person.id, "governance", T0))

    def test_a_maintainer_needs_no_competence_record(self) -> None:
        self.register.appoint(self.world.appointment("maintainer", capacity="maintainer", competence=[]), T0)

    def test_revoking_checks_nothing_that_could_block_it(self) -> None:
        record = copy(self.world.appointment("reviewer", status="revoked", domains=["retired_domain"])["record"])
        self.register.appoint(self.world.authority.sign("owner", record), T0)
        record = copy(self.world.conflict("reviewer", "agent", status="withdrawn")["record"])
        record["payload"]["against"] = "worker:departed"
        self.register.report_conflict(self.world.authority.sign("owner", reseal(record)), T0)

    def test_status_shows_no_identity(self) -> None:
        self.register.appoint(self.world.appointment("reviewer"), T0)
        record = verify(self.register.status(T1))
        self.assertNotIn(IDS["reviewer"], str(record))
        filled = [item["domain"] for item in record["payload"]["roles"] if item["status"] == "FILLED"]
        self.assertEqual(filled, ["governance"])

    def test_qualified_answers_the_memory_hook(self) -> None:
        self.register.appoint(self.world.appointment("reviewer", ("arithmetic",)), T0)
        self.register.appoint(self.world.appointment("maintainer", ("arithmetic",), capacity="maintainer"), T0)
        hook = self.register.hook(lambda: T1)
        self.assertTrue(hook(IDS["reviewer"], "arithmetic"))
        self.assertFalse(hook(IDS["reviewer"], "privacy"))
        self.assertFalse(hook(IDS["maintainer"], "arithmetic"))
        self.assertFalse(hook("reviewer:stranger", "arithmetic"))
        self.assertFalse(self.register.hook(lambda: AFTER)(IDS["reviewer"], "arithmetic"))


class Approval(Case):
    def test_a_reviewers_past_affiliation_with_an_author_voids_an_approval(self) -> None:
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")
        author = self.world.authority.principal(IDS["agent"])
        self.world.store.remember_controller(IDS["reviewer"], author.controller)
        self.judged("NO_DECISION", "self_review")
        self.refused("self_review", self.register.decide, self.world.decision(), T1)

    def test_a_reviewers_past_affiliation_with_the_coordinator_blocks_approval(self) -> None:
        coordinator = self.world.authority.principal(IDS["coordinator"])
        self.world.store.remember_controller(IDS["reviewer"], coordinator.controller)
        self.refused("reviewer_is_coordinator", self.register.decide, self.world.decision(), T1)

    def setUp(self) -> None:
        super().setUp()
        self.world.ready()

    def test_an_independent_approval_passes_until_it_expires(self) -> None:
        self.register.decide(self.world.decision(), T1)
        self.assertEqual(self.judged("PASS", "independently_reviewed")["valid_until"], EXPIRES)
        self.judged("NO_DECISION", "appointment_expired", now=AFTER)

    def test_validity_ends_with_the_appointment(self) -> None:
        self.register.decide(self.world.decision(expires_at=LATER), T1)
        self.assertEqual(self.judged("PASS")["valid_until"], EXPIRES)

    def test_another_session_of_the_same_author_is_self_review(self) -> None:
        self.register.appoint(self.world.appointment("same_author"), T0)
        self.refused("self_review", self.register.decide, self.world.decision("same_author"), T1)
        self.judged("NO_DECISION", "domain_uncovered")

    def test_maintainer_and_ai_reviews_are_kept_apart(self) -> None:
        self.register.appoint(self.world.appointment("maintainer", capacity="maintainer"), T0)
        self.register.appoint(self.world.appointment("assistant", nature="ai_system", capacity="assistant"), T0)
        self.refused("capacity_mismatch", self.register.decide, self.world.decision("maintainer"), T1)
        self.refused("capacity_mismatch", self.register.decide, self.world.decision("assistant"), T1)
        self.register.decide(self.world.decision("maintainer", basis="maintainer_review"), T1)
        self.register.decide(self.world.decision("assistant", basis="ai_assistance"), T1)
        payload = self.judged("NO_DECISION", "domain_uncovered")
        self.assertEqual((payload["maintainer"], payload["ai_assistance"]), ("PASS", 1))

    def test_force_push_and_scope_change_reopen(self) -> None:
        for changes in (
            {"head_commit": NEXT}, {"diff_digest": digest("f")}, {"domains": ["governance", "privacy"]},
        ):
            with self.subTest(changes=changes):
                world = ReviewWorld().ready()
                self.addCleanup(world.close)
                old = world.decision()
                world.register.decide(old, T1)
                world.register.request(world.request(**changes), T1)
                found = world.register.assess(REVIEW, T1)
                self.assertEqual(found.outcome, "NO_DECISION")
                self.assertIn("stale_review", found.reasons)
                self.refused("stale_review", world.register.decide, old, T1)

    def test_every_affected_domain_needs_cover(self) -> None:
        self.register.request(self.world.request(domains=["governance", "rights"]), T0)
        self.register.decide(self.world.decision(), T1)
        payload = self.judged("NO_DECISION", "domain_uncovered")
        self.assertEqual([item["status"] for item in payload["domains"]], ["APPROVED", "UNCOVERED"])
        self.register.appoint(self.world.appointment("rights_expert", ("rights",)), T0)
        self.refused("domain_not_held", self.register.decide, self.world.decision(
            "rights_expert", domains=["governance", "rights"]), T1)
        self.register.decide(self.world.decision("rights_expert", domains=["rights"]), T1)
        self.judged("PASS")

    def test_evidence_must_have_been_read(self) -> None:
        self.refused("evidence_not_reviewed", self.register.decide, self.world.decision(evidence=[digest("0")]), T1)

    def test_a_reviewer_may_abstain(self) -> None:
        self.register.decide(self.world.decision(outcome="NO_DECISION"), T1)
        self.judged("NO_DECISION", "reviewer_abstained", "domain_uncovered")

    def test_a_decision_expires_exactly_on_time(self) -> None:
        self.refused("review_expired", self.register.decide, self.world.decision(expires_at=T1), T1)
        self.register.decide(self.world.decision(expires_at=T1), T0)
        self.assertEqual(self.register.assess(REVIEW, T0).payload["valid_until"], T1)
        self.judged("NO_DECISION", "review_expired")

    def test_validity_ends_with_the_appointing_owner(self) -> None:
        end = "2030-02-01T00:00:00Z"
        short = Principal("governance:short", "governance", frozenset({"policy_owner"}), "org-s", end)
        self.world.authority.enroll(short, "short", b"s" * 32, end)
        IDS["short"] = short.id
        self.world.register.appoint(self.world.appointment("reviewer", by="short"), T0)
        self.world.register.decide(self.world.decision(), T0)
        self.assertEqual(self.world.register.assess(REVIEW, T1).payload["valid_until"], end)
        self.judged("NO_DECISION", "appointment_unsupported", now=end)

    def test_validity_is_the_earliest_of_several(self) -> None:
        self.register.appoint(self.world.appointment("rights_expert"), T0)
        self.register.decide(self.world.decision(), T0)
        self.register.decide(self.world.decision("rights_expert", expires_at="2030-02-01T00:00:00Z"), T0)
        self.assertEqual(self.judged("PASS")["valid_until"], "2030-02-01T00:00:00Z")

    def test_a_decision_stays_with_its_own_review(self) -> None:
        self.register.decide(self.world.decision(), T1)
        request = self.world.store.records.head("reviewer.request", REVIEW)["payload"]
        self.register.request(self.world.tell(
            "coordinator", "reviewer.request", "review_coordinator", "synthetic:review:2", request), T0)
        other = self.register.assess("synthetic:review:2", T1)
        self.assertEqual((other.outcome, other.reasons), ("NO_DECISION", ("domain_uncovered",)))
        self.refused("unknown_review", self.register.assess, "synthetic:review:3", T1)

    def test_a_decision_must_be_filed_under_its_own_name(self) -> None:
        moved = copy(self.world.decision()["record"])
        moved["envelope"]["subject"]["id"] = "synthetic:review:2:by:reviewer:one"
        self.refused("subject_mismatch", self.register.decide, self.world.authority.sign("reviewer", reseal(moved)), T1)

    def test_a_decision_about_another_commit_is_stale(self) -> None:
        self.refused("stale_review", self.register.decide, self.world.decision(head_commit=NEXT), T1)

    def test_a_clean_result_gives_only_its_own_reason(self) -> None:
        self.register.decide(self.world.decision(), T1)
        self.assertEqual(self.register.assess(REVIEW, T1).reasons, ("independently_reviewed",))

    def test_records_without_an_authenticator_do_not_count(self) -> None:
        self.world.store.records.append(self.world.decision()["record"])
        self.judged("NO_DECISION", "unauthenticated")

    def test_an_unsupported_outcome_is_not_an_abstention(self) -> None:
        self.refused("unsupported_outcome", self.register.decide, self.world.decision(outcome="ALLOW"), T1)

    def test_a_new_policy_epoch_voids_approvals(self) -> None:
        self.register.decide(self.world.decision(), T1)
        self.world.store.advance_epoch(self.world.ledger, "rules_changed")
        self.judged("NO_DECISION", "stale_policy_epoch")


class Conflicts(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.ready()

    def test_a_declared_conflict_leaves_only_abstention(self) -> None:
        declared = [{"against": IDS["agent"], "nature": "funding"}]
        self.refused("conflict_declared", self.register.decide, self.world.decision(conflicts=declared), T1)
        self.register.decide(self.world.decision(outcome="NO_DECISION", conflicts=declared), T1)
        self.judged("NO_DECISION", "reviewer_abstained")

    def test_qualified_for_an_author_sees_conflicts_and_sides(self) -> None:
        def ask(*authors: str, reviewer: str = IDS["reviewer"], domain: str = "governance", now: str = T1) -> bool:
            return self.register.qualified_for(reviewer, domain, authors, now)

        agent = IDS["agent"]
        self.assertTrue(ask(agent))
        self.assertFalse(ask())
        self.assertFalse(ask("agent:stranger"))
        self.assertFalse(ask(agent, "agent:stranger"))
        self.assertFalse(ask(agent, domain="no-such-domain"))
        self.assertFalse(ask(agent, now=AFTER))
        self.assertFalse(ask(agent, reviewer="reviewer:stranger"))
        self.assertFalse(ask(agent, IDS["reviewer"]))
        self.register.report_conflict(self.world.conflict("reviewer", "agent"), T0)
        self.assertTrue(self.register.qualified(IDS["reviewer"], "governance", T1))
        self.assertFalse(ask(agent))

    def test_a_known_conflict_must_be_declared(self) -> None:
        self.register.report_conflict(self.world.conflict("reviewer", "agent"), T0)
        self.refused("conflict_undisclosed", self.register.decide, self.world.decision(), T1)

    def test_a_conflict_found_later_voids_the_approval(self) -> None:
        self.register.decide(self.world.decision(), T1)
        # Recorded against colleagues on both sides: the parties behind them are what matters.
        self.register.report_conflict(self.world.conflict("colleague", "parser"), T1)
        self.judged("NO_DECISION", "conflict_undisclosed")

    def test_a_conflict_with_someone_else_does_not_block(self) -> None:
        self.register.report_conflict(self.world.conflict("reviewer", "owner"), T0)
        self.register.report_conflict(self.world.conflict("rights_expert", "agent"), T0)
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")

    def test_a_conflict_lift_is_reopened_when_its_owners_affiliation_is_found(self) -> None:
        self.register.report_conflict(self.world.conflict("reviewer", "agent"), T0)
        self.register.report_conflict(self.world.conflict("reviewer", "agent", by="deputy", status="withdrawn"), T0)
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")
        author = self.world.authority.principal(IDS["agent"])
        self.world.store.remember_controller(IDS["deputy"], author.controller)
        self.judged("NO_DECISION", "conflict_undisclosed")

    def test_a_conflict_must_name_enrolled_people(self) -> None:
        record = copy(self.world.conflict("reviewer", "agent")["record"])
        record["payload"]["against"] = "worker:stranger"
        self.refused("unknown_principal", self.register.report_conflict,
                     self.world.authority.sign("owner", reseal(record)), T0)

    def test_a_conflict_outlives_whoever_reported_it(self) -> None:
        self.world.register.decide(self.world.decision(), T0)
        self.world.register.report_conflict(self.world.conflict("reviewer", "agent", by="deputy"), T0)
        self.world.store.revoke(IDS["deputy"])
        self.judged("NO_DECISION", "conflict_undisclosed")

    def test_only_an_uninvolved_owner_lifts_a_conflict(self) -> None:
        report = self.world.register.report_conflict
        report(self.world.conflict("reviewer", "agent"), T0)
        lifted = self.world.conflict("reviewer", "agent", by="worker_owner", status="withdrawn")
        self.refused("owner_not_independent", report, lifted, T0)

    def test_a_conflict_cannot_be_overwritten_with_other_people(self) -> None:
        report = self.world.register.report_conflict
        report(self.world.conflict("reviewer", "agent"), T0)
        subject = "synthetic:conflict:reviewer:agent"
        for who, against in (("colleague", "agent"), ("reviewer", "issuer")):
            body = {"reviewer": IDS[who], "against": IDS[against], "nature": "employment", "status": "active"}
            other = self.world.tell("owner", "reviewer.conflict", "policy_owner", subject, body)
            self.refused("conflict_people_changed", report, other, T0)

    def test_a_withdrawn_conflict_no_longer_blocks(self) -> None:
        self.register.report_conflict(self.world.conflict("reviewer", "agent"), T0)
        self.register.report_conflict(self.world.conflict("reviewer", "agent", by="deputy", status="withdrawn"), T0)
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")
        # Whoever lifted it has since lost their authority.
        self.world.store.revoke(IDS["deputy"])
        self.judged("NO_DECISION", "conflict_undisclosed")


class Revocation(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.ready()
        self.record = self.register.decide(self.world.decision(), T1)

    def test_each_way_of_withdrawing_authority(self) -> None:
        self.judged("PASS")
        for item in (IDS["reviewer"], "key:reviewer", self.record["envelope"]["digest"], IDS["owner"]):
            with self.subTest(item=item):
                world = ReviewWorld().ready()
                self.addCleanup(world.close)
                world.register.decide(world.decision(), T1)
                world.store.revoke(item)
                self.assertEqual(world.register.assess(REVIEW, T1).outcome, "NO_DECISION")

    def test_a_revoked_appointment(self) -> None:
        self.register.appoint(self.world.appointment("reviewer", status="revoked"), T1)
        self.judged("NO_DECISION", "appointment_revoked")
        self.refused("appointment_revoked", self.register.decide, self.world.decision(), T1)

    def test_a_request_loses_its_coordinator(self) -> None:
        self.world.store.revoke(IDS["coordinator"])
        self.judged("NO_DECISION", "request_revoked")

    def test_restoring_the_product_ledger_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            store = str(Path(folder) / "governance.db")
            world = ReviewWorld(store).ready()
            world.register.decide(world.decision(), T1)
            world.register.appoint(world.appointment("reviewer", status="revoked"), T1)
            world.close()
            again = ReviewWorld(store)  # A new, empty product ledger.
            self.addCleanup(again.close)
            self.assertIn("appointment_revoked", again.register.assess(REVIEW, T1).reasons)


class Dissent(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.ready()
        self.register.appoint(self.world.appointment("rights_expert"), T0)

    def test_a_rejection_fails(self) -> None:
        self.register.decide(self.world.decision(outcome="FAIL"), T1)
        self.assertEqual(self.judged("FAIL", "independently_rejected")["route"], "owner")

    def test_a_dissent_is_not_outvoted_and_goes_to_the_owner(self) -> None:
        self.register.decide(self.world.decision(), T1)
        self.register.decide(self.world.decision("rights_expert", outcome="FAIL"), T1)
        self.assertEqual(self.judged("NO_DECISION", "contested")["route"], "owner")

    def test_a_dissent_outlives_its_author(self) -> None:
        self.register.decide(self.world.decision(), T1)
        self.register.decide(self.world.decision("rights_expert", outcome="FAIL"), T1)
        self.world.store.revoke(IDS["rights_expert"])
        self.judged("NO_DECISION", "contested", "revoked")

    def test_a_dissent_on_older_code_does_not_follow(self) -> None:
        self.register.decide(self.world.decision("rights_expert", outcome="FAIL"), T1)
        self.register.request(self.world.request(head_commit=NEXT), T1)
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS", "stale_review")

    def test_a_rejection_under_a_revoked_request_decides_nothing(self) -> None:
        self.register.decide(self.world.decision(outcome="FAIL"), T1)
        self.world.store.revoke(IDS["coordinator"])
        self.judged("NO_DECISION", "request_revoked")

    def test_a_rejection_need_not_read_everything(self) -> None:
        self.register.decide(self.world.decision(outcome="FAIL", evidence=[]), T1)
        self.judged("FAIL")

    def test_only_a_dissent_can_be_resolved(self) -> None:
        approval = self.register.decide(self.world.decision(), T1)["envelope"]["digest"]
        request = self.world.store.records.head("reviewer.request", REVIEW)["envelope"]["digest"]
        for target in (approval, request, digest("0")):
            self.refused("unknown_dissent", self.register.resolve, self.world.tell(
                "owner", "reviewer.resolution", "policy_owner", "synthetic:resolution:1",
                {"dissent": target, "rationale": digest("a")}), T1)

    def test_a_revoked_maintainer_leaves_no_dissent(self) -> None:
        self.register.appoint(self.world.appointment("maintainer", capacity="maintainer"), T0)
        self.register.decide(self.world.decision("maintainer", outcome="FAIL", basis="maintainer_review"), T1)
        self.register.decide(self.world.decision(), T1)
        self.assertEqual(self.judged("PASS")["maintainer"], "FAIL")
        self.world.store.revoke(IDS["maintainer"])
        self.assertEqual(self.judged("PASS")["maintainer"], "NO_DECISION")

    def test_the_owner_may_close_a_dissent_but_not_approve(self) -> None:
        dissent = self.register.decide(self.world.decision("rights_expert", outcome="FAIL"), T1)
        payload = {"dissent": dissent["envelope"]["digest"], "rationale": digest("a")}
        inside = self.world.tell("worker_owner", "reviewer.resolution", "policy_owner", "synthetic:resolution:1", payload)
        self.refused("reviewer_not_independent", self.register.resolve, inside, T1)
        self.register.resolve(self.world.tell(
            "owner", "reviewer.resolution", "policy_owner", "synthetic:resolution:1", payload), T1)
        self.judged("NO_DECISION", "dissent_resolved", "domain_uncovered")
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")

    def test_a_resolution_is_reopened_when_its_owners_affiliation_is_found(self) -> None:
        dissent = self.register.decide(self.world.decision("rights_expert", outcome="FAIL"), T1)
        payload = {"dissent": dissent["envelope"]["digest"], "rationale": digest("a")}
        self.register.resolve(self.world.tell(
            "owner", "reviewer.resolution", "policy_owner", "synthetic:resolution:1", payload), T1)
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")
        author = self.world.authority.principal(IDS["agent"])
        self.world.store.remember_controller(IDS["owner"], author.controller)
        self.judged("NO_DECISION", "contested")

    def test_a_revoked_change_of_mind_brings_the_dissent_back(self) -> None:
        for who in ("decision", "person"):
            with self.subTest(revoked=who):
                world = ReviewWorld().ready()
                world.register.appoint(world.appointment("rights_expert"), T0)
                world.register.decide(world.decision("rights_expert"), T0)
                world.register.decide(world.decision("reviewer", "FAIL"), T0)
                forged = world.register.decide(world.decision("reviewer", "PASS"), T1)
                self.assertEqual(world.register.assess(REVIEW, T1).outcome, "PASS")
                world.store.revoke(forged["envelope"]["digest"] if who == "decision" else IDS["reviewer"])
                found = world.register.assess(REVIEW, T1)
                self.assertEqual(found.outcome, "NO_DECISION")
                self.assertIn("contested", found.reasons)
                world.close()

    def test_a_change_of_mind_outlives_an_ordinary_expiry(self) -> None:
        end = "2030-02-01T00:00:00Z"
        brief = Principal("reviewer:brief", "governance", frozenset({"reviewer"}), "org-t", end)
        self.world.authority.enroll(brief, "brief", b"t" * 32, end)
        IDS["brief"] = brief.id
        self.world.register.appoint(self.world.appointment("brief"), T0)
        self.world.register.decide(self.world.decision("reviewer"), T0)
        for outcome in ("FAIL", "PASS"):
            self.world.register.decide(self.world.decision("brief", outcome), T0)
        self.judged("PASS", "independently_reviewed", now=end)

    def test_a_revoked_revision_does_not_bring_back_an_older_approval(self) -> None:
        self.world.register.decide(self.world.decision("reviewer"), T0)
        later = self.world.register.decide(self.world.decision("reviewer", expires_at="2030-05-01T00:00:00Z"), T0)
        self.world.store.revoke(later["envelope"]["digest"])
        self.judged("NO_DECISION", "revoked")

    def test_a_reviewer_can_change_their_mind(self) -> None:
        first = self.register.decide(self.world.decision(outcome="FAIL"), T1)
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")
        self.assertIsNotNone(self.world.store.records.get(first["envelope"]["digest"]))


ORDINARY = {"repo_index"}  # Code that no particular domain has to read.
PATHS = ["src/reviewer/domains.py", "src/verifier/verifier.py"]


class Scope(Case):
    """An appointment is for named places, and an approval is for the paths that were read."""

    def appoint(self, who: str = "reviewer", *paths: str, repository: str = REPOSITORY) -> None:
        self.register.appoint(self.world.appointment(
            who, scopes=[{"repository": repository, "paths": list(paths) or None}]), T0)

    def decide(self, who: str = "reviewer", *paths: str, **changes: object) -> None:
        named = {"schema_version": "1.1.0", "paths": list(paths)} if paths else {}
        self.register.decide(self.world.decision(who, **named, **changes), T1)

    def test_an_appointment_says_what_it_is_for(self) -> None:
        old = copy(self.world.appointment("reviewer")["record"])
        old["payload"]["schema_version"] = "1.0.0"
        del old["payload"]["scopes"]
        self.refused("scope_not_stated", self.register.appoint,
                     self.world.authority.sign("owner", reseal(old)), T0)
        # One kept before this rule existed counts for nothing either.
        self.register.statements.keep(self.world.authority.sign("owner", old))
        self.register.request(self.world.request(), T0)
        self.refused("scope_not_stated", self.register.decide, self.world.decision(), T1)
        self.assertFalse(self.register.qualified(IDS["reviewer"], "governance", T1))

    def test_malformed_scopes(self) -> None:
        for scope, code in (({"repository": "github.com/fzkml/unknown", "paths": None}, "unmapped_repository"),
                            ({"repository": REPOSITORY, "paths": ["src/../"]}, "unclassified_path"),
                            ({"repository": REPOSITORY, "paths": ["src//"]}, "unclassified_path")):
            self.refused(code, self.register.appoint, self.world.appointment("reviewer", scopes=[scope]), T0)

    def test_outside_the_appointment(self) -> None:
        self.appoint("reviewer", "src/verifier/")
        self.register.request(self.world.request(paths=PATHS), T0)
        self.refused("outside_appointment", self.decide)
        self.refused("outside_appointment", self.decide, "reviewer", PATHS[0])
        self.refused("path_not_requested", self.decide, "reviewer", "src/verifier/other.py")
        self.decide("reviewer", PATHS[1])
        found = self.judged("NO_DECISION", "paths_uncovered", "domain_uncovered")
        self.assertEqual((found["domains"][0]["status"], found["domains"][0]["uncovered"]), ("UNCOVERED", [PATHS[0]]))

    def test_two_people_may_share_the_paths(self) -> None:
        self.appoint("reviewer", "src/verifier/")
        self.appoint("colleague", "src/reviewer/")
        self.register.request(self.world.request(paths=PATHS), T0)
        self.decide("reviewer", PATHS[1])
        self.decide("colleague", PATHS[0])
        self.assertEqual(self.judged("PASS")["domains"][0]["uncovered"], [])
        # One of them says no: the domain is contested, whoever covered the rest.
        self.decide("colleague", PATHS[0], outcome="FAIL")
        self.judged("NO_DECISION", "contested")

    def test_a_narrowed_appointment_takes_the_approval_away(self) -> None:
        self.appoint("reviewer")
        self.register.request(self.world.request(paths=PATHS), T0)
        self.decide()
        self.judged("PASS")
        self.appoint("reviewer", "src/verifier/")
        self.judged("NO_DECISION", "outside_appointment", "domain_uncovered")

    def test_each_domain_reads_its_own_paths(self) -> None:
        both = ["src/verifier/verifier.py", "src/intake/x.py", "docs/x.md"]
        self.appoint("reviewer")
        self.register.appoint(self.world.appointment("rights_expert", ("rights", "software")), T0)
        self.register.request(self.world.request(paths=both, domains=["governance", "rights", "software"]), T0)
        self.decide("reviewer", *both[:2])
        self.decide("rights_expert", *both[1:], domains=["rights", "software"])
        self.judged("PASS")
        # A domain that no path asks for, but the coordinator did, reads everything.
        self.register.appoint(self.world.appointment("colleague", ("privacy",)), T0)
        self.register.request(self.world.request(paths=both, domains=["governance", "privacy", "rights", "software"]), T0)
        self.decide("colleague", both[0], domains=["privacy"])
        rows = {row["domain"]: row for row in self.judged("NO_DECISION", "paths_uncovered")["domains"]}
        self.assertEqual(rows["privacy"]["uncovered"], sorted(both[1:]))

    def test_qualified_for_a_place(self) -> None:
        self.appoint("reviewer", "src/verifier/")
        def held(*paths: str, repository: str | None = REPOSITORY) -> bool:
            return self.register.qualified_for(IDS["reviewer"], "governance", [IDS["agent"]], T1,
                                               repository=repository, paths=paths)

        self.assertTrue(held("src/verifier/verifier.py"))
        self.assertFalse(held("src/verifier/verifier.py", "src/reviewer/domains.py"))
        self.assertFalse(held("src/verifier/verifier.py", repository="github.com/fzkml/fzkml-os"))
        self.assertFalse(held())  # Named a repository and no path.
        self.assertFalse(held("src/verifier/verifier.py", repository=None))
        self.assertTrue(held(repository=None))

    def test_a_role_is_filled_only_when_every_place_is(self) -> None:
        self.appoint("reviewer", "src/verifier/")
        def filled() -> list[str]:
            return [row["domain"] for row in self.register.status(T1)["payload"]["roles"] if row["status"] == "FILLED"]

        self.assertEqual(filled(), [])
        self.appoint("colleague")
        self.assertEqual(filled(), ["governance"])

    def test_the_coordinator_does_not_judge(self) -> None:
        # The deputy's side opened the request, so nobody on that side reviews it.
        person = Principal("reviewer:sibling", "governance", frozenset({"reviewer"}), "org-a", LATER)
        self.world.authority.enroll(person, "sibling", b"sibling".ljust(32, b"-"), LATER)
        IDS["sibling"] = person.id
        self.addCleanup(IDS.pop, "sibling")
        self.appoint("sibling")
        self.register.request(self.world.request(), T0)
        self.refused("reviewer_is_coordinator", self.register.decide, self.world.decision("sibling"), T1)
        self.register.decide(self.world.decision("sibling", outcome="NO_DECISION"), T1)

    def test_shared_roles_are_shown(self) -> None:
        self.appoint("reviewer")
        self.register.request(self.world.request(), T0)
        self.decide()
        self.assertEqual(self.judged("PASS")["separation"],
                         {"appointer_is_author": False, "coordinator_is_author": False})
        self.register.request(self.world.request(authors=[IDS["owner"], IDS["coordinator"]]), T0)
        self.decide()
        self.assertEqual(self.judged("PASS")["separation"],
                         {"appointer_is_author": True, "coordinator_is_author": True})


class Superseded(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.ready()
        self.register.decide(self.world.decision(), T1)

    def test_an_approval_does_not_outlive_its_evidence(self) -> None:
        for status in ("superseded", "withdrawn"):
            self.judged("PASS")
            self.register.supersede(self.world.notice(status=status), T1)
            self.assertEqual(self.judged("NO_DECISION", "evidence_superseded")["superseded"], EVIDENCE)
            self.refused("evidence_superseded", self.register.request, self.world.request(), T1)
            self.setUp()

    def test_new_evidence_needs_a_new_review(self) -> None:
        self.register.supersede(self.world.notice(), T1)
        self.register.request(self.world.request(evidence=[digest("f")]), T1)
        self.judged("NO_DECISION", "stale_review")
        self.register.decide(self.world.decision(evidence=[digest("f")]), T1)
        self.judged("PASS")

    def test_other_evidence_changes_nothing(self) -> None:
        self.register.supersede(self.world.notice(digest("9")), T1)
        self.judged("PASS")

    def test_a_rejection_stands(self) -> None:
        self.register.decide(self.world.decision(outcome="FAIL"), T1)
        self.register.supersede(self.world.notice(), T1)
        self.judged("FAIL", "evidence_superseded")

    def test_a_notice_is_believed_after_its_speaker_is_revoked(self) -> None:
        self.register.supersede(self.world.notice(), T1)
        self.world.store.revoke(IDS["coordinator"])
        self.assertIn("evidence_superseded", self.register.assess(REVIEW, T1).reasons)

    def test_malformed_notices(self) -> None:
        for change in ({"replaced_by": None}, {"replaced_by": EVIDENCE[0]}, {"status": "withdrawn"}):
            statement = self.world.tell("coordinator", "reviewer.evidence", "review_coordinator",
                                        evidence_subject(EVIDENCE[0]),
                                        {"evidence": EVIDENCE[0], "status": "superseded", "replaced_by": digest("f"), **change})
            self.refused("replacement_mismatch", self.register.supersede, statement, T1)
        statement = self.world.tell("coordinator", "reviewer.evidence", "review_coordinator", "reviewer:evidence:other",
                                    self.world.notice()["record"]["payload"])
        self.refused("subject_mismatch", self.register.supersede, statement, T1)
        self.refused("role_not_held", self.register.supersede, self.world.tell(
            "reviewer", "reviewer.evidence", "review_coordinator", evidence_subject(EVIDENCE[0]),
            self.world.notice()["record"]["payload"]), T1)


class Requests(Case):
    def test_a_new_path_domain_requires_a_new_request(self) -> None:
        self.world.ready()
        self.register.decide(self.world.decision(), T1)
        self.judged("PASS")
        self.register.maps = {REPOSITORY: {**REPOSITORIES[REPOSITORY], "src/verifier/": ["governance", "privacy"]}}
        payload = self.judged("NO_DECISION", "request_domain_missing", "domain_uncovered")
        self.assertEqual({row["domain"]: row["status"] for row in payload["domains"]},
                         {"governance": "APPROVED", "privacy": "UNCOVERED"})

    def test_paths_decide_the_domains(self) -> None:
        self.assertEqual(required_domains(REPOSITORY, ["src/intake/x.py", "docs/x.md"]), {"governance", "rights", "software"})
        self.refused("domain_missing", self.register.request, self.world.request(domains=["privacy"]), T0)

    def test_unknown_places_are_refused(self) -> None:
        for path in ("elsewhere/x.py", "src/../LICENSE", "/etc/passwd", "README.md.bak"):
            with self.subTest(path=path):
                self.refused("unclassified_path", required_domains, REPOSITORY, [path])
        for directory in Path(__file__).parents[1].joinpath("src").iterdir():
            if directory.is_dir() and not directory.name.startswith(("_", ".")):
                # Falling back to plain engineering is a choice somebody has to make.
                own = required_domains(REPOSITORY, [f"src/{directory.name}/"])
                self.assertEqual(own == {"software"}, directory.name in ORDINARY, directory.name)
        self.refused("unmapped_repository", self.register.request, self.world.request(
            repository="github.com/fzkml/unknown"), T0)
        self.refused("unknown_domain", self.register.request, self.world.request(
            domains=["alchemy", "governance"]), T0)
        self.register.request(self.world.request(domains=sorted(DOMAINS)), T0)

    def test_an_unknown_author_is_refused(self) -> None:
        self.refused("unknown_principal", self.register.request, self.world.request(authors=["worker:stranger"]), T0)

    def test_results_are_kept_as_revisions(self) -> None:
        self.world.ready()
        first = self.register.qualify(REVIEW, T0)
        self.register.decide(self.world.decision(), T1)
        second = self.register.qualify(REVIEW, T1)
        outcomes = [item["envelope"]["decision"]["outcome"] for item in (first, second)]
        self.assertEqual(outcomes, ["NO_DECISION", "PASS"])
        self.assertEqual(second["envelope"]["revision"], 2)
        self.assertEqual(second["payload"]["head_commit"], HEAD)

    def test_recording_inside_a_callers_transaction_is_refused(self) -> None:
        with self.world.store.transaction():
            self.refused("inside_transaction", self.register.appoint, self.world.appointment("reviewer"), T0)


class Packets(ContractTest):
    """A packet prepares a review of one domain. It must cover the domain and claim nothing."""

    FOLDER = Path(__file__).parents[1] / "docs/review/packets"
    HEADINGS = ["Question", "Revision under review", "Scope in this repository", "Expertise needed",
                "Evidence to inspect first", "Reproduce", "Accept only if", "Known limits"]

    def section(self, text: str, heading: str) -> str:
        return text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0].strip()

    def test_every_domain_has_one(self) -> None:
        self.assertEqual({path.stem for path in self.FOLDER.glob("*.md")} - {"README"}, DOMAINS)

    def test_each_is_complete(self) -> None:
        for domain in sorted(DOMAINS):
            with self.subTest(domain=domain):
                text = (self.FOLDER / f"{domain}.md").read_text(encoding="utf-8")
                self.assertEqual(re.findall(r"^## (.+)$", text, re.M), self.HEADINGS)
                self.assertIn("No reviewer is appointed", text)
                self.assertTrue(all(self.section(text, heading) for heading in self.HEADINGS))
                commits = re.findall(r"^\| FZKML/([a-z-]+) \| `([0-9a-f]{40})` \|$", text, re.M)
                evidence = re.findall(r"^\| (\S+) \| `(\S+)` \| \S", self.section(text, "Evidence to inspect first"), re.M)
                self.assertTrue(evidence)
                # Every repository that is cited has its exact revision.
                self.assertEqual({name for name, _ in commits}, {"model", *(name for name, _ in evidence)})
                self.assertIn(f"git checkout {dict(commits)['model']}", self.section(text, "Reproduce"))

    def test_the_scope_is_the_whole_domain(self) -> None:
        # Otherwise a review could follow the packet and still leave paths uncovered.
        for domain in sorted(DOMAINS):
            text = (self.FOLDER / f"{domain}.md").read_text(encoding="utf-8")
            named = re.findall(r"^- `(.+)`$", self.section(text, "Scope in this repository"), re.M)
            mapped = [path for path, domains in REPOSITORIES[REPOSITORY].items() if domain in domains]
            self.assertEqual(sorted(named), sorted(mapped), domain)
