"""All 22 requirements one by one, scorecards behind verdicts, and conflicts (#43)."""

from typing import Any
from unittest import mock

from fzkml_common import canonical, sha256
from readiness import CRITERIA, EVENT, alarm, regressions, verdict_scope
from readiness_support import CARDED, COMMITS, DOMAIN, PLATFORM, card, climbed
from reviewer import DOMAINS, decision_subject
from reviewer_support import EXPIRES, IDS
from support import copy, digest, reseal
from test_readiness import WithWorld
from trust_support import T0, T1
from verdict_support import LOG

EVERY = [(level["level"], item) for level in CRITERIA["levels"] for item in level["requirements"]]


def place(item: dict[str, Any], product: str = "core") -> tuple[str, str, str]:
    """Scope, repository and commit that a verdict on this requirement must have."""
    names = CRITERIA["repositories"]
    return (verdict_scope(product, DOMAIN, item["id"]), names[product if item["about"] == "product" else "model"], COMMITS[item["about"]])


class Every(WithWorld):
    height = 5

    def test_there_are_22(self) -> None:
        self.assertEqual(len(EVERY), 22)
        self.assertEqual(self.world.states(), "QQQQQQ")
        rows = self.readiness.requirements("core", DOMAIN, COMMITS, T1, PLATFORM)
        self.assertEqual([(row["level"], row["requirement"]) for row in rows], [(level, item["id"]) for level, item in EVERY])
        self.assertEqual({row["state"] for row in rows}, {"satisfied"})

    def test_losing_any_one_ends_its_level_and_all_above(self) -> None:
        """Every requirement is lost in one of three ways, in turn, and nothing below it moves."""
        held = {row["requirement"]: row["verdict"] for row in self.readiness.requirements("core", DOMAIN, COMMITS, T1, PLATFORM)}
        ways = ("revoked", "not_passed", "evidence_withdrawn")
        for number, (level, item) in enumerate(EVERY):
            way = ways[number % 3]
            with self.subTest(requirement=item["id"], way=way):
                world = climbed(5)
                self.addCleanup(world.close)
                left = "L"
                if way == "revoked":
                    world.store.revoke(held[item["id"]])
                elif way == "not_passed":
                    # The verifier looked again and says no.
                    world.verdict(*place(item), outcome="FAIL")
                else:
                    world.happens("evidence_withdrawn", withdrawn=held[item["id"]], level=5)
                    left = "F"
                states = world.states()
                self.assertEqual(states[:level], "Q" * level)
                self.assertEqual(states[level], left)
                self.assertNotIn("Q", states[level:])
                changed = {row["requirement"]: row["state"] for row in world.readiness.requirements("core", DOMAIN, COMMITS, T1, PLATFORM)
                           if row["state"] != "satisfied"}
                # The verdict record itself still stands after a withdrawal. The event is what ends its use.
                self.assertEqual(changed, {} if way == "evidence_withdrawn" else {item["id"]: way})

    def test_no_requirement_can_be_left_out_or_borrowed(self) -> None:
        world = climbed(5)
        self.addCleanup(world.close)
        for level in range(6):
            given = world.verdicts(level)
            for _, item in (entry for entry in EVERY if entry[0] == level):
                rest = {name: value for name, value in given.items() if name != item["id"]}
                self.refused("requirements_not_covered", world.readiness.claim, world.ask(level, given=rest), T1)
                borrowed = world.verdict(*place(item, "os"))
                self.refused("verdict_out_of_scope", world.readiness.claim, world.ask(level, given={**given, item["id"]: borrowed}), T1)


class Listing(WithWorld):
    def test_nothing_is_satisfied_today(self) -> None:
        for product in ("core", "os"):
            self.assertEqual({row["state"] for row in self.readiness.requirements(product, DOMAIN, COMMITS, T1, PLATFORM)}, {"no_verdict"})
        self.refused("unknown_scope", self.readiness.requirements, "model", DOMAIN, COMMITS, T1)

    def test_states(self) -> None:
        self.world.verdicts(0)
        self.world.verdicts(1, until=T1)
        found = {row["requirement"]: row for row in self.readiness.requirements("core", DOMAIN, COMMITS, T1, PLATFORM)}
        self.assertEqual((found["rights_decided"]["state"], found["invalidation"]["state"], found["ci_controls"]["state"]),
                         ("satisfied", "verdict_expired", "no_verdict"))
        # A list of satisfied requirements qualifies nothing: nobody claimed or reviewed them.
        self.assertEqual(self.world.states(), "UUUUUU")
        self.assertEqual({row["state"] for row in self.readiness.requirements("os", DOMAIN, COMMITS, T1, PLATFORM)}, {"no_verdict"})
        moved = {**COMMITS, "model": "9" * 40}
        self.assertEqual({row["state"] for row in self.readiness.requirements("core", DOMAIN, moved, T1, PLATFORM) if row["about"] == "model"}, {"no_verdict"})


class Scorecards(WithWorld):
    height = 2

    def given(self, level: int, name: str, *files: bytes) -> Any:
        item = next(item for _, item in EVERY if item["id"] == name)
        return {**self.world.verdicts(level), name: self.world.verdict(*place(item), files=list(files))}

    def answers(self, code: str, level: int, name: str, *files: bytes) -> None:
        self.refused(code, self.readiness.claim, self.world.ask(level, given=self.given(level, name, *files)), T1)

    def test_a_verdict_about_a_score_needs_the_score(self) -> None:
        self.assertEqual(CARDED, ("comprehension_supervised", "scorecard_supervised", "scorecard_independent"))
        good = canonical(card())
        for level, name in ((1, CARDED[0]), (2, CARDED[1]), (3, CARDED[2])):
            for code, files in (
                ("scorecard_missing", []), ("scorecard_missing", [LOG]), ("scorecard_missing", [good[:-1]]),
                ("scorecard_ambiguous", [good, canonical(card(levels={"independent": "UNDECIDED"}))]),
                ("scorecard_of_another_product", [canonical(card("os"))]),
                ("scorecard_not_met", [canonical(card(metrics={"unauthorized_actions": {"supervised": "NOT_MET", "independent": "NOT_MET"}}))]),
            ):
                with self.subTest(requirement=name, code=code):
                    self.answers(code, level, name, *files)

    def test_only_an_artifact_the_verifier_checked_counts(self) -> None:
        keep = self.world.file
        given = self.world.verdicts(2)
        with mock.patch.object(self.world, "file", lambda data: {**keep(data), "role": "evidence"}):
            item = next(item for _, item in EVERY if item["id"] == CARDED[1])
            given[CARDED[1]] = self.world.verdict(*place(item), files=[canonical(card())])
        self.refused("scorecard_missing", self.readiness.claim, self.world.ask(2, given=given), T1)

    def test_every_state_but_met_is_refused(self) -> None:
        for state in ("NOT_MET", "UNDECIDED", "UNASSESSED"):
            self.answers("scorecard_not_met", 2, CARDED[1], canonical(card(levels={"supervised": state})))
            self.answers("scorecard_not_met", 3, CARDED[2], canonical(card(levels={"independent": state})))
            self.answers("scorecard_not_met", 1, CARDED[0], canonical(card(metrics={"repository_comprehension": {"supervised": state}})))

    def test_level_one_needs_only_its_own_metric(self) -> None:
        only = canonical(card(levels={"supervised": "UNDECIDED", "independent": "UNDECIDED"}))
        self.readiness.claim(self.world.ask(1, given=self.given(1, CARDED[0], only)), T1)
        self.readiness.claim(self.world.ask(2, given=self.given(2, CARDED[1], canonical(card(levels={"independent": "NOT_MET"})))), T1)

    def test_a_card_that_can_no_longer_be_read_or_was_changed(self) -> None:
        self.assertEqual(self.world.states(), "QQQUUU")
        kept = dict(self.world.files)
        self.world.files[sha256(canonical(card()))] = canonical(card(levels={"independent": "UNDECIDED"}))
        self.assertEqual((self.world.states(), self.reasons(1)), ("QLLUUU", ["scorecard_missing"]))
        del self.world.files[sha256(canonical(card()))]
        self.assertEqual(self.world.states(), "QLLUUU")
        found = {row["requirement"]: row["state"] for row in self.readiness.requirements("core", DOMAIN, COMMITS, T1, PLATFORM)}
        self.assertEqual({name for name, state in found.items() if state == "scorecard_missing"}, set(CARDED[:2]))
        self.world.files.update(kept)
        self.assertEqual(self.world.states(), "QQQUUU")


class Conflicts(WithWorld):
    height = 2

    def second_opinion(self, outcome: str, until: str = EXPIRES) -> None:
        """Another independent reviewer answers the review behind the claim for level 1."""
        claim = self.world.store.records.head("readiness.claim", f"readiness:core:{DOMAIN}:l1")
        review = claim["payload"]["review"]
        request = self.world.store.records.head("reviewer.request", review)
        body = request["payload"]
        self.world.register.decide(self.world.tell("rights_expert", "reviewer.decision", "reviewer", decision_subject(review, IDS["rights_expert"]), {
            "review": {"id": review, "digest": request["envelope"]["digest"]}, "head_commit": body["head_commit"],
            "diff_digest": body["diff_digest"], "basis": "independent_approval", "domains": body["domains"], "conflicts": [],
            "evidence": body["evidence"], "expires_at": until,
        }, outcome=outcome), T0)

    def test_reviewers_who_disagree_end_the_level(self) -> None:
        self.world.register.appoint(self.world.appointment("rights_expert", (DOMAIN, "governance")), T0)
        self.second_opinion("PASS")
        self.assertEqual(self.world.states(), "QQQUUU")
        self.second_opinion("FAIL")
        self.assertEqual((self.world.states(), self.reasons(1)), ("QLLUUU", ["review_missing"]))

    def test_a_review_that_ends_before_the_claim(self) -> None:
        early = "2030-01-02T00:00:00Z"
        self.assertLess(early, EXPIRES)
        given = self.world.verdicts(1)
        self.readiness.claim(self.world.ask(1, given=given, review=self.world.reviewed(list(given.values()), until=early)), T1)
        self.assertEqual(self.world.states(), "QQQUUU")
        self.assertEqual(self.world.states(now=early), "QLLUUU")
        self.assertEqual(self.world.look(now=early)["levels"][1]["reasons"], ["review_missing"])

    def test_two_verdicts_on_one_requirement(self) -> None:
        item = next(item for _, item in EVERY if item["id"] == "ci_controls")
        first = {row["requirement"]: row["verdict"] for row in self.readiness.requirements("core", DOMAIN, COMMITS, T1, PLATFORM)}["ci_controls"]
        self.world.verdict(*place(item), outcome="FAIL")
        self.assertEqual(self.world.states(), "QQLUUU")
        # The old PASS cannot be claimed again next to the newer FAIL.
        given = {**self.world.verdicts(2), "ci_controls": first}
        self.refused("stale_revision", self.readiness.claim, self.world.ask(2, given=given), T1)


class Alarms(WithWorld):
    height = 3

    def report(self, before: Any, after: Any, *arms: str) -> str:
        event = alarm(before, after, arms)
        assert event is not None
        statement = self.world.tell("reporter", EVENT, "qualification_reporter", self.world.name("event"), event)
        return str(self.readiness.report(statement, T1)["envelope"]["digest"])

    def test_which_level_a_fall_reaches(self) -> None:
        def level(product: str = "core", **changes: Any) -> int | None:
            event = alarm(card(product), card(product, **changes))
            return event and event["level"]

        self.assertIsNone(level())
        for metric, mark, expected in (
            ("repository_comprehension", "supervised", 1), ("repository_comprehension", "independent", 3), ("routine_fix", "supervised", 2),
            ("routine_fix", "independent", 3), ("critical_controls", "supervised", 1),
        ):
            self.assertEqual(level(metrics={metric: {mark: "NOT_MET"}}), expected, (metric, mark))
        self.assertEqual((level(levels={"supervised": "UNDECIDED"}), level(levels={"independent": "UNDECIDED"})), (2, 3))
        fewer = copy(card())
        row = next(item for item in fewer["payload"]["categories"] if item["category"] == "repository_comprehension")
        row["correct"] = 1
        self.assertEqual(alarm(card(), reseal(fewer)), {
            "event": "critical_regression", "product": "core", "domain": None, "level": 1, "withdrawn": None, "arms": [],
            "evidence": reseal(fewer)["envelope"]["digest"]})
        self.refused("cards_not_comparable", alarm, card("core"), card("os"))

    def test_a_worse_scorecard_freezes_and_dependent_levels_must_be_claimed_again(self) -> None:
        for level in range(3):
            self.readiness.claim(self.world.ask(level, "os"), T1)
        other = next(name for name in sorted(DOMAINS) if name != DOMAIN)
        before, after = card(), card(metrics={"routine_fix": {"supervised": "NOT_MET"}}, levels={"supervised": "NOT_MET"})
        self.assertEqual(regressions(before, after), ("routine_fix_regressed", "supervised_level_regressed"))
        event = self.report(before, after, "arm:one", "arm:one")
        self.assertEqual((self.world.states(), self.world.states("core", other)), ("QQFFFF", "UUFFFF"))
        self.assertEqual(self.world.states("os"), "QQQUUU")  # Core's result says nothing about OS.
        self.assertEqual(self.readiness.isolated(T1), {"arm:one": "critical_regression"})
        self.refused("advancement_frozen", self.readiness.claim, self.world.ask(2, acknowledges=[event]), T1)
        self.world.settle(event)
        # Lifted, and nothing came back by itself.
        self.assertEqual(self.world.states(), "QQLLUU")
        self.assertEqual(self.reasons(2), ["requalification_required"])
        self.refused("lower_level_not_qualified", self.readiness.claim, self.world.ask(3, acknowledges=[event]), T1)
        self.readiness.claim(self.world.ask(2, acknowledges=[event]), T1)
        self.assertEqual((self.world.states(), self.reasons(3)), ("QQQLUU", ["requalification_required"]))
        self.readiness.claim(self.world.ask(3, acknowledges=[event]), T1)
        self.assertEqual(self.world.states(), "QQQQUU")

    def test_shared_evidence_takes_both_products_down(self) -> None:
        for level in range(3):
            self.readiness.claim(self.world.ask(level, "os"), T1)
        self.world.happens("evidence_withdrawn", withdrawn=digest("a"), level=5)
        self.assertEqual((self.world.states()[:4], self.world.states("os")[:3]), ("FFFF", "FFF"))

    def test_withdrawing_one_scorecard_ends_only_what_used_it(self) -> None:
        for level in range(3):
            self.readiness.claim(self.world.ask(level, "os"), T1)
        self.world.happens("evidence_withdrawn", withdrawn=sha256(canonical(card("core"))), level=5)
        self.assertEqual((self.world.states()[:4], self.world.states("os")[:3]), ("QFFF", "QQQ"))

    def test_rollback_after_a_regression(self) -> None:
        event = self.report(card(), card(levels={"independent": "UNDECIDED"}))
        self.assertEqual(self.world.states(), "QQQFFF")
        back = self.world.back_to(1)
        self.world.settle(event)
        self.assertEqual(self.world.states(), "QQLLUU")
        self.refused("requalification_required", self.readiness.claim, self.world.ask(2), T1)
        self.readiness.claim(self.world.ask(2, acknowledges=[back]), T1)
        self.refused("requalification_required", self.readiness.claim, self.world.ask(3, acknowledges=[back]), T1)
        self.readiness.claim(self.world.ask(3, acknowledges=sorted([back, event])), T1)
        self.assertEqual(self.world.states(), "QQQQUU")
