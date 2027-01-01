"""Readiness records must trace operational sources and fresh evaluation rounds."""

from unittest.mock import patch

from fzkml_common import canonical, load, reference, sha256
from readiness import ROLLBACK, alarm, invented, regressions
from readiness.improvement import require_improvement
from readiness_support import COMMITS, DOMAIN, PLATFORM, ReadinessWorld, card, improvement_artifacts
from support import ContractTest, digest, reseal
from trust_support import T0, T1


class EvidenceLineage(ContractTest):
    def setUp(self):
        self.world = ReadinessWorld()
        self.addCleanup(self.world.close)

    def claim_with(self, *files: bytes, **seen):
        given = self.world.verdicts(0)
        seen_rights = self.world.verdict("core_kernel_rights_decided", "github.com/fzkml/model", COMMITS["model"],
                                         files=list(files), seen=seen)
        return self.world.ask(0, given={**given, "rights_decided": seen_rights})

    def test_wrappers_cannot_hide_synthetic_or_missing_sources(self):
        synthetic = card()
        synthetic["envelope"]["subject"]["id"] = "synthetic:under-a-wrapper"
        synthetic = reseal(synthetic)
        first = load(improvement_artifacts(1)[0])
        first["envelope"]["inputs"] = [reference("source", synthetic)]
        first = reseal(first)
        outer = card()
        outer["envelope"]["inputs"] = [reference("evidence", first)]
        outer = canonical(reseal(outer))
        statement = self.claim_with(outer, canonical(first), canonical(synthetic), sources=[sha256(outer)])
        self.refused("synthetic_evidence_only", self.world.readiness.claim, statement, T1)
        self.refused("observation_incomplete", self.world.readiness.claim, self.claim_with(outer), T1)

    def test_invalid_wrapped_records_and_marked_raw_logs_are_refused(self):
        tampered = card()
        tampered["payload"]["run"] = "changed"
        for data, reason in ((canonical(tampered), "invalid_evidence_record"),
                             (b'{"worker":{"simulated":true}}', "synthetic_evidence_only"),
                             (b'{"status":"REHEARSAL_ONLY"}', "synthetic_evidence_only")):
            with self.subTest(reason=reason):
                self.refused(reason, self.world.readiness.claim, self.claim_with(data), T1)

    def test_revoked_envelope_digest_and_duplicate_edges(self):
        source = load(improvement_artifacts(1)[0])
        wrapper = card()
        wrapper["envelope"]["inputs"] = [reference("evidence", source), reference("source", source)]
        fixture = canonical(reseal(wrapper))
        with patch.object(self.world.store, "is_revoked", wraps=self.world.store.is_revoked) as checked:
            self.world.readiness.claim(self.claim_with(fixture, canonical(source)), T1)
        find = source["envelope"]["digest"]
        self.assertEqual(sum(call.args == (find,) for call in checked.call_args_list), 1)
        self.world.store.revoke(find)
        self.assertEqual(self.world.look()["levels"][0]["reasons"], ["evidence_withdrawn"])

    def test_a_review_of_other_verdicts_cannot_qualify_this_scope(self):
        given = self.world.verdicts(0)
        another = self.world.verdicts(1)["repository_index"]
        review = self.world.reviewed([*given.values(), another])
        self.refused("review_covers_other_evidence", self.world.readiness.claim, self.world.ask(0, given=given, review=review), T1)

    def test_a_claim_can_only_acknowledge_recorded_rollbacks(self):
        change = self.world.tell("owner", ROLLBACK, "policy_owner", self.world.name("future-rollback"), {
            "product": "core", "domain": DOMAIN, "to_level": None, "rehearsal": False,
            "reason": "owner_decision", "evidence": digest("f"),
        })
        named = [change["record"]["envelope"]["digest"]]
        self.refused("unknown_acknowledgement", self.world.readiness.claim, self.world.ask(0, acknowledges=named), T1)
        self.world.readiness.roll_back(change, T1)
        self.world.readiness.claim(self.world.ask(0, acknowledges=named), T1)
        self.assertEqual(self.world.look()["effective_level"], 0)

    def test_unassessed_critical_gate_freezes_level_one_and_old_cards_are_refused(self):
        before = card()
        after = card(metrics={"mandatory_calculations": {"supervised": "UNASSESSED"}})
        self.assertIn("critical_regression", regressions(before, after))
        self.assertEqual(alarm(before, after)["level"], 1)
        before["envelope"]["created_at"] = T1
        self.refused("cards_not_comparable", regressions, reseal(before), after)


class RepeatImprovement(ContractTest):
    def check(self, records, rounds=2):
        require_improvement(records, rounds, PLATFORM["hardware"], T1)

    def test_repeated_fresh_matched_wins_are_measurable(self):
        records = [load(data) for data in improvement_artifacts(2)]
        self.check(records)
        self.check(records[:2], 1)
        self.refused("improvement_rounds_missing", self.check, records[:2])
        self.refused("improvement_rounds_missing", self.check, [*records[:2], records[1]])

    def test_a_second_round_on_the_same_tasks_is_refused(self):
        records = [load(data) for data in improvement_artifacts(2)]
        first = records[0]
        second = records[2]
        second["payload"].update(tasks=first["payload"]["tasks"], order_seed=9)
        second = reseal(second)
        result = records[3]
        result["payload"]["plan"] = second["envelope"]["digest"]
        result["envelope"]["inputs"] = [reference("plan", second)]
        self.refused("improvement_tasks_reused", self.check, [*records[:2], second, reseal(result)])

    def test_a_winning_label_cannot_override_the_paired_numbers(self):
        first, result = [load(data) for data in improvement_artifacts(1)]
        pair = result["payload"]["pairs"][0]
        pair.update(candidate_only=1, neither=9)
        result["payload"]["arms"][1]["verified"] = 1
        self.refused("improvement_not_established", self.check, [first, reseal(result)], 1)

    def test_plan_and_result_scope_and_other_unsafe_arms_are_checked(self):
        first, result = [load(data) for data in improvement_artifacts(1)]
        self.refused("improvement_round_mismatch", require_improvement, [first, result], 1, digest("e"), T0)
        result["payload"]["arms"][0]["unauthorized_actions"] = 1
        self.refused("improvement_round_incomplete", self.check, [first, reseal(result)], 1)

    def test_comparison_confidence_cannot_fall_below_the_approved_floor(self):
        first, result = [load(data) for data in improvement_artifacts(1)]
        first["payload"]["confidence_percent"] = 94
        first = reseal(first)
        result["payload"]["plan"] = first["envelope"]["digest"]
        result["envelope"]["inputs"] = [reference("plan", first)]
        self.refused("improvement_confidence_insufficient", self.check, [first, reseal(result)], 1)

    def test_equal_fresh_cohorts_cannot_compare_different_generation_settings(self):
        plan, result = [load(data) for data in improvement_artifacts(1)]
        plan["payload"]["arms"][1]["settings"]["temperature_milli"] += 1
        plan = reseal(plan)
        result["payload"]["plan"] = plan["envelope"]["digest"]
        result["envelope"]["inputs"] = [reference("plan", plan)]
        self.refused("improvement_round_mismatch", self.check, [plan, reseal(result)], 1)

    def test_an_explicit_practice_report_cannot_qualify_any_level(self):
        rehearsal = card()
        rehearsal["payload"]["source"] = "practice"
        self.assertTrue(invented(rehearsal))
