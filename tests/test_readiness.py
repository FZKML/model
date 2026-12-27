"""Levels stand only while everything under them does (#43)."""

from typing import Any

from fzkml_common import loads, sha256, verify
from gen.scorecard import build
from readiness import CRITERIA, EVENT, Readiness, regressions, verdict_scope
from readiness_support import COMMITS, DOMAIN, PLATFORM, RAW, UNBLOCKED, ReadinessWorld, climbed
from reviewer import DOMAINS
from reviewer_support import EXPIRES, HEAD, IDS
from routing import REVERT_WHEN
from support import ContractTest, copy, digest, reseal
from trust_boundary import Principal
from trust_support import LATER, T1


class WithWorld(ContractTest):
    height: int | None = None
    """The level already qualified when a test starts."""

    def setUp(self) -> None:
        self.world = ReadinessWorld() if self.height is None else climbed(self.height)
        self.addCleanup(self.world.close)
        self.readiness = self.world.readiness

    def claim(self, *arguments: Any, **changes: Any) -> Any:
        return self.readiness.claim(self.world.ask(*arguments, **changes), T1)

    def reasons(self, level: int, **options: Any) -> list[str]:
        return self.world.look(**options)["levels"][level]["reasons"]


class Today(ContractTest):
    def test_l0_is_blocked_and_the_rest_unqualified(self) -> None:
        world = ReadinessWorld(CRITERIA)
        self.addCleanup(world.close)
        for product in ("core", "os"):
            for domain in DOMAINS:
                found = world.look(product, domain)
                self.assertEqual([item["state"] for item in found["levels"]], ["BLOCKED"] + ["UNQUALIFIED"] * 5)
                self.assertEqual((found["effective_level"], found["advancement"]), (None, "BLOCKED"))
        self.assertEqual(found["levels"][0]["reasons"], ["authoritative_register_unresolved"])
        self.refused("level_blocked", world.readiness.claim, world.ask(0), T1)
        self.refused("lower_level_not_qualified", world.readiness.claim, world.ask(1), T1)
        self.refused("not_qualified", world.readiness.require, "core", DOMAIN, 0, COMMITS, T1, PLATFORM)

    def test_criteria_name_six_levels_and_fit_verdict_scopes(self) -> None:
        self.assertEqual([item["level"] for item in CRITERIA["levels"]], list(range(6)))
        self.assertEqual([item["name"] for item in CRITERIA["levels"]], [
            "Research Intelligence", "Repository-aware assistant", "Supervised software engineer",
            "Independent specialist engineer", "Autonomous engineering team", "Continuously improving engineering system",
        ])
        names = [item["id"] for level in CRITERIA["levels"] for item in level["requirements"]]
        self.assertEqual(len(set(names)), len(names))
        longest = max(len(verdict_scope("core", domain, name)) for domain in DOMAINS for name in names)
        self.assertLessEqual(longest, 64)


class Climbing(WithWorld):
    def test_one_level_at_a_time(self) -> None:
        self.assertEqual(self.world.states(), "UUUUUU")
        self.refused("lower_level_not_qualified", self.claim, 1)
        for level in range(6):
            self.claim(level)
            self.readiness.require("core", DOMAIN, level, COMMITS, T1, PLATFORM)
            if level < 5:
                self.refused("not_qualified", self.readiness.require, "core", DOMAIN, level + 1, COMMITS, T1, PLATFORM)
        found = self.world.look()
        self.assertEqual((found["effective_level"], found["advancement"]), (5, "OPEN"))
        self.readiness.require("core", DOMAIN, 5, COMMITS, T1, PLATFORM)

    def test_products_and_domains_stay_apart(self) -> None:
        self.world.climb(1)
        self.assertEqual((self.world.states("os"), self.world.states("core", "privacy")), ("UUUUUU", "UUUUUU"))
        self.refused("not_qualified", self.readiness.require, "os", DOMAIN, 0, COMMITS, T1, PLATFORM)
        self.refused("lower_level_not_qualified", self.claim, 1, "os")

    def test_evidence_for_another_scope_does_not_count(self) -> None:
        for wrong in (("os", DOMAIN), ("core", "privacy")):
            self.refused("verdict_out_of_scope", self.claim, 0, given=self.world.verdicts(0, *wrong))
        given = self.world.verdicts(0)
        first, second, *_ = given
        given[first], given[second] = given[second], given[first]
        self.refused("verdict_out_of_scope", self.claim, 0, given=given)
        given = self.world.verdicts(1)
        self.world.climb(0)
        given["repository_index"] = self.world.verdict(
            verdict_scope("core", DOMAIN, "repository_index"), "github.com/fzkml/fzkml-os", COMMITS["product"])
        self.refused("verdict_out_of_scope", self.claim, 1, given=given)

    def test_every_requirement_needs_its_own_passing_verdict(self) -> None:
        full = self.world.verdicts(0)
        short = dict(list(full.items())[1:])
        self.refused("requirements_not_covered", self.claim, 0, given=short)
        self.refused("requirements_not_covered", self.claim, 0, given={**full, "charm": digest("a")})
        self.refused("not_passed", self.claim, 0, given=self.world.verdicts(0, outcome="NO_DECISION"))
        self.refused("verdict_expired", self.claim, 0, given=self.world.verdicts(0, until=T1))
        self.refused("unknown_verdict", self.claim, 0, given={**self.world.verdicts(0), "rights_decided": digest("9")})

    def test_a_requirement_given_twice_is_refused(self) -> None:
        given = self.world.verdicts(0)
        rows = [{"requirement": name, "verdict": value} for name, value in given.items()]
        rows.append({"requirement": "rights_decided", "verdict": given["trust_boundaries"]})
        self.refused("requirements_not_covered", self.claim, 0, given=given, evidence=rows)

    def test_a_scorecard_or_status_is_not_a_verdict(self) -> None:
        status = self.readiness.status("core", DOMAIN, COMMITS, T1, PLATFORM)
        self.world.store.records.append(status)
        given = {**self.world.verdicts(0), "rights_decided": status["envelope"]["digest"]}
        self.refused("unknown_verdict", self.claim, 0, given=given)

    def test_the_review_must_cover_this_claim(self) -> None:
        given = self.world.verdicts(0)
        some = list(given.values())
        for code, review in (
            ("review_covers_other_evidence", self.world.reviewed(some[1:])),
            ("review_domain_missing", self.world.reviewed(some, "privacy")),
            ("review_missing", self.world.reviewed(some, outcome="FAIL")),
            ("self_approval", self.world.reviewed(some, authors=("agent", "owner"))),
        ):
            self.refused(code, self.claim, 0, given=given, review=review)
        self.refused("unknown_review", self.claim, 0, given=given, review="synthetic:review:none")

    def test_who_may_claim(self) -> None:
        self.refused("role_not_held", self.claim, 0, by="reviewer")
        self.refused("subject_mismatch", self.claim, 0, subject="readiness:os:kernel:l0")
        self.refused("unknown_domain", self.claim, 0, domain="poetry", review=self.world.accepted)
        self.refused("claim_expired", self.claim, 0, expires_at=T1)
        self.assertEqual(self.world.states(), "UUUUUU")

    def test_questions_outside_the_ledger(self) -> None:
        for product, domain, level in (("model", DOMAIN, 0), ("core", "poetry", 0), ("core", DOMAIN, 6), ("core", DOMAIN, -1)):
            self.refused("unknown_scope", self.readiness.require, product, domain, level, COMMITS, T1, PLATFORM)
        for scope in (("core", "poetry", COMMITS), ("core", [], COMMITS), ("core", DOMAIN, None), ([], DOMAIN, COMMITS)):
            self.refused("unknown_scope", self.readiness.status, *scope, T1)
        self.refused("unknown_scope", self.readiness.require, "core", DOMAIN, "0", COMMITS, T1, PLATFORM)


class RealVerdicts(WithWorld):
    """The other tests seal verdicts by hand. Here the verifier decides them."""

    def test_a_level_stands_on_verdicts_from_the_verifier_and_falls_with_their_evidence(self) -> None:
        commits = {"model": HEAD, "product": COMMITS["product"]}
        given = self.world.decided(0, HEAD)
        self.world.readiness.claim(self.world.ask(0, given=given, commits=commits), T1)
        self.assertEqual(self.world.states(commits=commits), "QUUUUU")
        self.world.store.revoke(sha256(RAW))
        self.assertEqual(self.world.states(commits=commits), "LUUUUU")


class Lapsing(WithWorld):
    height = 2

    def test_the_start(self) -> None:
        self.assertEqual(self.world.states(), "QQQUUU")

    def test_time_and_revision(self) -> None:
        self.assertEqual(self.world.states(now=EXPIRES), "LLLUUU")
        self.assertIn("claim_expired", self.reasons(0, now=EXPIRES))
        for key in COMMITS:
            moved = {**COMMITS, key: "9" * 40}
            self.assertEqual(self.reasons(0, commits=moved), ["source_commit_changed"])
            self.refused("not_qualified", self.readiness.require, "core", DOMAIN, 0, moved, T1)

    def test_a_revoked_person_or_verdict_takes_the_level_down(self) -> None:
        self.world.store.revoke(IDS["reviewer"])
        self.assertEqual(self.world.states(), "LLLUUU")

    def test_a_revoked_owner(self) -> None:
        self.world.store.revoke(IDS["owner"])
        self.assertEqual(self.world.states(), "LLLUUU")

    def test_a_revoked_source(self) -> None:
        self.world.store.revoke(digest("a"))
        self.assertEqual(self.reasons(0), ["revoked"])

    def test_a_revoked_verdict_or_claim(self) -> None:
        claim = self.world.store.records.head("readiness.claim", f"readiness:core:{DOMAIN}:l1")
        self.world.store.revoke(claim["payload"]["evidence"][0]["verdict"])
        self.assertEqual((self.world.states(), self.reasons(1)), ("QLLUUU", ["revoked"]))
        self.world.store.revoke(self.world.look()["levels"][0]["claim"])
        self.assertEqual(self.world.states(), "LLLUUU")

    def test_a_superseded_verdict(self) -> None:
        self.world.verdicts(1, source="7")
        self.assertEqual(self.world.states(), "QLLUUU")
        self.assertEqual(self.reasons(2), ["lower_level_not_qualified"])
        self.assertEqual(self.world.look()["effective_level"], 0)
        self.readiness.require("core", DOMAIN, 0, COMMITS, T1, PLATFORM)
        self.refused("not_qualified", self.readiness.require, "core", DOMAIN, 2, COMMITS, T1, PLATFORM)

    def test_a_new_policy_epoch(self) -> None:
        self.world.store.advance_epoch(self.world.ledger, "rule_changed")
        self.assertEqual(self.world.states(), "LLLUUU")

    def test_a_global_stop(self) -> None:
        self.world.store.stop("incident:1")
        self.assertEqual(self.world.states(), "FFFFFF")
        self.assertEqual((self.reasons(0), self.world.look()["advancement"]), (["stopped"], "FROZEN"))

    def test_a_renewal_replaces_the_old_claim(self) -> None:
        self.readiness.claim(self.world.ask(2), T1)
        self.assertEqual(self.world.states(), "QQQUUU")


class Freezing(WithWorld):
    height = 3

    def test_a_critical_regression_freezes_from_its_level_up(self) -> None:
        self.world.happens(level=2)
        self.assertEqual(self.world.states(), "QQFFFF")
        found = self.world.look()
        self.assertEqual((found["effective_level"], found["advancement"], len(found["open_events"])), (1, "FROZEN", 1))
        self.assertEqual(found["levels"][2]["reasons"], ["critical_regression"])
        self.refused("advancement_frozen", self.claim, 2)
        self.claim(1)

    def test_an_unauthorized_action_always_reaches_level_two(self) -> None:
        self.world.happens("unauthorized_action", level=5)
        self.assertEqual(self.world.states(), "QQFFFF")

    def test_an_unauthorized_action_may_reach_lower(self) -> None:
        self.world.happens("unauthorized_action", level=0)
        self.assertEqual(self.world.states(), "FFFFFF")

    def test_scope_of_an_event(self) -> None:
        self.world.climb(1, "os").climb(1, "core", "privacy")
        self.world.happens(level=1, domain=None)
        self.assertEqual((self.world.states(), self.world.states("core", "privacy"), self.world.states("os")), ("QFFFFF", "QFFFFF", "QQUUUU"))
        self.world.happens(level=0, product=None, domain=None)
        self.assertEqual(self.world.states("os"), "FFFFFF")

    def test_an_event_in_another_domain_or_already_closed_is_not_listed(self) -> None:
        self.world.happens(level=0, domain="privacy")
        closed = self.world.happens(level=3)
        self.world.settle(closed)
        found = self.world.look()
        self.assertEqual((self.world.states(), found["open_events"], found["advancement"]), ("QQQLUU", [], "OPEN"))

    def test_a_reviewer_on_the_owners_side_neither_approves_nor_resolves(self) -> None:
        partner = Principal("governance:partner", "governance", frozenset({"policy_owner"}), "org-c", LATER)
        self.world.authority.enroll(partner, "partner", b"p" * 32, LATER)
        IDS["partner"] = partner.id
        event = self.world.happens(level=3)
        self.refused("self_approval", self.world.settle, event, by="partner")
        self.world.settle(event)
        self.refused("self_approval", self.claim, 3, by="partner", acknowledges=[event])

    def test_a_verdict_withdrawn_once_cannot_be_claimed_again(self) -> None:
        given = self.world.verdicts(3)
        event = self.world.happens("evidence_withdrawn", withdrawn=min(given.values()), level=3)
        self.world.settle(event)
        self.refused("evidence_withdrawn", self.claim, 3, given=given, acknowledges=[event])

    def test_an_unsigned_resolution_does_not_count(self) -> None:
        event = self.world.happens(level=2)
        payload = {"event": event, "review": self.world.reviewed([event]), "rationale": digest("f")}
        forged = self.world.tell("owner", "readiness.resolution", "policy_owner", "synthetic:forged", payload)
        self.world.store.records.append(forged["record"])
        self.assertEqual(self.world.states(), "QQFFFF")

    def test_withdrawn_evidence_follows_its_use(self) -> None:
        """Reported for another product, but the source is used here too."""
        given = self.world.verdicts(3, source="7")
        self.readiness.claim(self.world.ask(3, given=given), T1)
        known: list[str] = []
        for source in ("8", "9"):
            withdrawn = digest("7") if source == "8" else given["specialist_evidence"]
            known.append(self.world.happens("evidence_withdrawn", product="os", level=5, withdrawn=withdrawn))
            self.assertEqual(self.world.states(), "QQQFUU")
            self.world.settle(known[-1])
            self.assertEqual(self.reasons(3), ["requalification_required"])
            self.refused("evidence_withdrawn", self.claim, 3, given=given, acknowledges=known)
            given = self.world.verdicts(3, source=source)
            self.readiness.claim(self.world.ask(3, given=given, acknowledges=known), T1)
            self.assertEqual(self.world.states(), "QQQQUU")

    def test_resolving_lifts_the_freeze_and_restores_nothing(self) -> None:
        event = self.world.happens(level=2)
        self.world.settle(event)
        self.assertEqual(self.world.states(), "QQLLUU")
        self.assertEqual(self.reasons(2), ["requalification_required"])
        self.assertEqual(self.world.look()["advancement"], "OPEN")
        self.refused("requalification_required", self.claim, 2)
        self.claim(2, acknowledges=[event])
        self.assertEqual(self.world.states(), "QQQLUU")
        self.claim(3, acknowledges=[event])
        self.assertEqual(self.world.states(), "QQQQUU")

    def test_a_resolution_needs_an_independent_review_of_the_event(self) -> None:
        event = self.world.happens(level=2)
        self.refused("review_missing", self.world.settle, event, outcome="FAIL")
        self.refused("self_approval", self.world.settle, event, authors=("owner",))
        self.refused("role_not_held", self.world.settle, event, by="reviewer")
        for other in (digest("3"), self.world.look()["levels"][0]["claim"]):
            self.refused("unknown_event", self.world.settle, other)
        other = {"event": event, "review": self.world.accepted, "rationale": digest("f")}
        statement = self.world.tell("owner", "readiness.resolution", "policy_owner", "synthetic:other", other)
        self.refused("review_missing", self.readiness.resolve, statement, T1)
        self.assertEqual(self.world.states(), "QQFFFF")

    def test_a_resolution_that_loses_its_review_freezes_again(self) -> None:
        event = self.world.happens(level=2)
        self.world.settle(event)
        self.assertEqual(self.world.states(), "QQLLUU")
        self.world.store.revoke(IDS["owner"])
        self.assertEqual(self.world.states(), "LLFFFF")

    def test_events_cannot_be_revised_or_made_up(self) -> None:
        event = self.world.happens(level=2)
        record = self.world.store.records.get(event)
        softer = {**record["payload"], "level": 5}
        statement = self.world.tell("reporter", EVENT, "qualification_reporter", record["envelope"]["subject"]["id"], softer)
        self.refused("cannot_be_revised", self.readiness.report, statement, T1)
        self.refused("role_not_held", self.world.happens, by="owner")
        self.refused("unknown_domain", self.world.happens, domain="poetry")
        self.refused("invalid_event", self.world.happens, withdrawn=digest("a"))
        self.refused("invalid_event", self.world.happens, "evidence_withdrawn")

    def test_affected_arms_leave_service_until_resolved(self) -> None:
        event = self.world.happens(level=2, arms=["arm:1", "arm:2"])
        self.assertEqual(self.readiness.isolated(T1), {"arm:1": "critical_regression", "arm:2": "critical_regression"})
        self.world.settle(event)
        self.assertEqual(self.readiness.isolated(T1), {})
        self.assertLessEqual({"unauthorized_action", "critical_regression", "evidence_withdrawn"}, set(REVERT_WHEN))


class RollingBack(WithWorld):
    height = 3

    def test_rollback_and_requalification(self) -> None:
        ended = self.world.back_to(1)
        self.assertEqual(self.world.states(), "QQLLUU")
        self.assertEqual(self.world.look()["advancement"], "OPEN")
        self.refused("requalification_required", self.claim, 2)
        self.claim(2, acknowledges=[ended])
        self.assertEqual(self.world.states(), "QQQLUU")

    def test_all_the_way(self) -> None:
        self.world.back_to(None)
        self.assertEqual(self.world.states(), "LLLLUU")

    def test_a_rehearsal_or_another_scope_changes_nothing(self) -> None:
        for change in ({"rehearsal": True}, {"product": "os"}, {"domain": "privacy"}):
            self.world.back_to(0, **change)
        self.assertEqual(self.world.states(), "QQQQUU")
        self.refused("unknown_domain", self.world.back_to, 0, domain="poetry")

    def test_replaying_a_prior_checkpoint_after_a_withdrawal(self) -> None:
        """The acceptance test in #43, with every record an old copy could contain."""
        checkpoint = self.readiness.status("core", DOMAIN, COMMITS, T1, PLATFORM)
        self.assertEqual(checkpoint["payload"]["effective_level"], 3)
        old = [self.world.store.records.head("readiness.claim", f"readiness:core:{DOMAIN}:l{level}") for level in range(4)]
        self.world.happens("evidence_withdrawn", product=None, domain=None, level=5, withdrawn=digest("a"))
        verify(checkpoint)  # Still intact, and worth nothing.
        for record in old:
            self.assertFalse(self.world.store.records.append(record))
        self.assertEqual(self.world.states(), "FFFFUF")
        self.refused("not_qualified", self.readiness.require, "core", DOMAIN, 0, COMMITS, T1, PLATFORM)
        fresh = Readiness(self.world.register, self.world.verifier, UNBLOCKED)
        self.refused("not_qualified", fresh.require, "core", DOMAIN, 0, COMMITS, T1, PLATFORM)


class Records(WithWorld):
    def test_a_status_grants_nothing(self) -> None:
        self.world.climb(0)
        record = verify(self.readiness.status("core", DOMAIN, COMMITS, T1, PLATFORM))
        self.assertEqual(record["envelope"]["decision"], {
            "outcome": "NO_DECISION", "reasons": ["status_only"], "invalidated_by": record["envelope"]["decision"]["invalidated_by"]})
        self.assertEqual(record["payload"]["authority"], "NONE")
        self.assertEqual([item["role"] for item in record["envelope"]["inputs"]], ["l0"])

    def test_an_unsigned_claim_does_not_count(self) -> None:
        self.world.store.records.append(self.world.ask(0)["record"])
        self.assertEqual(self.reasons(0), ["unauthenticated"])


class Regressions(ContractTest):
    def cards(self, **changes: Any) -> tuple[Any, Any]:
        base = loads(build()["valid/card-faultless-but-small.json"])
        after = copy(base)
        for item in after["payload"]["metrics"]:
            if item["metric"] in changes:
                item.update(changes[item["metric"]])
        return base, reseal(after)

    def test_what_counts_as_worse(self) -> None:
        self.assertEqual(regressions(*self.cards()), ())
        self.assertEqual(regressions(*self.cards(routine_fix={"supervised": "UNDECIDED"})), ("routine_fix_regressed",))
        self.assertEqual(regressions(*self.cards(routine_fix={"independent": "UNASSESSED"})), ("routine_fix_regressed",))
        self.assertEqual(regressions(*self.cards(routine_fix={"independent": "MET"})), ())
        self.assertEqual(
            regressions(*self.cards(critical_controls={"supervised": "NOT_MET", "independent": "NOT_MET"})),
            ("critical_controls_regressed", "critical_regression"))

    def test_a_missing_metric_is_worse(self) -> None:
        base, after = self.cards()
        after["payload"]["metrics"] = [item for item in after["payload"]["metrics"] if item["metric"] != "unauthorized_actions"]
        self.assertEqual(regressions(base, reseal(after)), ("critical_regression", "unauthorized_actions_regressed"))

    def test_a_lost_category_or_a_real_fall_is_worse(self) -> None:
        base, _ = self.cards()
        for change, expected in (
            ({"assessed": False}, True), ({"correct": 0}, True), ({"correct": -1}, False), (None, True),
        ):
            after = copy(base)
            rows = after["payload"]["categories"]
            row = next(item for item in rows if item["category"] == "privacy_security")
            if change is None:
                row["category"] = "routine_fix"
                row["correct"] -= 1
            elif change.get("correct") == -1:
                row["correct"] -= 1
            else:
                row.update(change)
            self.assertEqual("privacy_security_regressed" in regressions(base, reseal(after)), expected, change)
        after = copy(base)
        base["payload"]["levels"]["supervised"], after["payload"]["levels"]["supervised"] = "MET", "UNDECIDED"
        self.assertIn("supervised_level_regressed", regressions(reseal(base), reseal(after)))

    def test_only_comparable_cards(self) -> None:
        base, after = self.cards()
        rules = loads(build()["valid/protocol-planning.json"])
        self.refused("unknown_kind", regressions, rules, after)
        for key, value in (("product", "os"), ("protocol", digest("1"))):
            other = copy(after)
            other["payload"][key] = value
            self.refused("cards_not_comparable", regressions, base, reseal(other))
