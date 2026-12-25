"""Reviewer register: who may approve what, and when an approval stops counting (#6)."""

import tempfile
from pathlib import Path

from fzkml_common import verify
from reviewer import DOMAINS, required_domains
from reviewer_support import EXPIRES, HEAD, IDS, NEXT, REPOSITORY, REVIEW, ReviewWorld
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


class Requests(Case):
    def test_paths_decide_the_domains(self) -> None:
        self.assertEqual(required_domains(REPOSITORY, ["src/intake/x.py", "docs/x.md"]), {"governance", "rights", "software"})
        self.refused("domain_missing", self.register.request, self.world.request(domains=["privacy"]), T0)

    def test_unknown_places_are_refused(self) -> None:
        for path in ("elsewhere/x.py", "src/../LICENSE", "/etc/passwd", "README.md.bak"):
            with self.subTest(path=path):
                self.refused("unclassified_path", required_domains, REPOSITORY, [path])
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
