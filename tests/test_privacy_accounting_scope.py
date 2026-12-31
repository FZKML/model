"""Synthetic negative cases for the L1 sum profile and observer release ledger."""

from fzkml_common import canonical, seal, verify
from privacy import assess
from privacy.assess import seal_assessment
from support import ACTOR, NOW, ContractTest
from toy_privacy import case, view


def scoped():
    return {**case(), "schema_version": "1.1.0", "sensitivity_scope": "synthetic_l1_clipped_integer_sum"}


def reasons(value):
    return {finding["code"] for finding in assess(value)["findings"]}


class AccountingScope(ContractTest):
    def test_verifier_cannot_treat_the_clean_aggregate_as_post_processing(self):
        value = scoped()
        value["observers"].append({"id": "verifier", "role": "reviewer", "members": []})
        value["claim"]["observers"].append("verifier")
        for item in value["items"]:
            value["views"].append({"observer": "verifier", "item": item["id"],
                                   "treatment": "not_visible", "shares": []})
        self.assertEqual(reasons(value), set())
        view(value, "verifier", "clean-sum")["treatment"] = "post_processing"
        report = assess(value)
        self.assertEqual(report["status"], "refused")
        self.assertIn({"code": "view_contradicts_itself", "subject": "verifier/clean-sum"}, report["findings"])

    def test_non_object_case_fails_schema_validation(self):
        for value in (None, [], "synthetic"):
            self.refused("schema_violation", assess, value)

    def test_exact_scoped_case_is_reproducible_without_assuring_privacy(self):
        value = scoped()
        record = seal(kind="observer.case", subject_id="synthetic:sum", payload=value, purpose="evaluation",
                      actor=ACTOR, policy_epoch=0, created_at=NOW)
        checked = seal_assessment(record, actor=ACTOR, created_at=NOW)
        self.assertEqual(checked, verify(checked))
        self.assertEqual(checked["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(reasons(value), set())
        for field in ("views", "releases", "rounds", "reservations", "observations"):
            value[field].reverse()
        replay = assess(value)
        self.assertNotEqual(replay.pop("case"), checked["payload"]["case"])
        self.assertEqual(replay, {key: member for key, member in checked["payload"].items() if key != "case"})

    def test_clipping_and_contributions_bound_the_noise_and_epsilon(self):
        value = scoped()
        value["claim"]["mechanism"]["max_contributions"] = 2
        self.assertTrue({"sensitivity_understated", "noise_undercalibrated", "epsilon_below_mechanism"} <= reasons(value))
        value["claim"]["mechanism"]["clipping"]["enforced_by"] = "assumed"
        self.assertIn("clipping_not_enforced", reasons(value))

    def test_add_remove_is_a_distinct_bound_for_varying_cohort(self):
        value = scoped()
        mechanism = value["claim"]["mechanism"]
        mechanism["participation"]["cohort"] = "varying"
        mechanism["adjacency"] = mechanism["sensitivity"]["adjacency"] = value["claim"]["accountant"]["adjacency"] = "add_remove"
        mechanism["sensitivity"]["value"] = 2
        self.assertNotIn("sensitivity_understated", reasons(value))
        mechanism["sensitivity"]["value"] = 1
        self.assertIn("sensitivity_understated", reasons(value))

    def test_no_sampling_amplification_in_this_integer_sum_profile(self):
        value = scoped()
        mechanism = value["claim"]["mechanism"]
        mechanism["participation"]["cohort"] = "varying"
        sample = {"scheme": "poisson", "rate": {"num": 1, "den": 2}, "secret": True}
        mechanism["sampling"] = value["claim"]["accountant"]["sampling"] = sample
        self.assertIn("amplification_unsupported", reasons(value))

    def test_refund_reorder_and_oversized_count_all_refuse(self):
        value = scoped()
        value["reservations"][1]["epsilon"] = {"num": 0, "den": 1}
        value["reservations"][1]["sequence"] = value["reservations"][2]["sequence"]
        value["rounds"][1]["attempts"] = 10**12
        self.assertTrue({"aborted_charge_refunded", "retry_order_invalid", "unaccounted_retry"} <= reasons(value))

    def test_per_release_and_composed_delta_remain_below_one(self):
        value = scoped()
        for key in ("delta_per_application", "delta_budget"):
            value["claim"]["accountant"][key] = {"num": 1, "den": 1}
        value["claim"]["delta"] = {"num": 1, "den": 1}
        value["reservations"][0]["delta"] = {"num": 1, "den": 1}
        subjects = {entry["subject"] for entry in assess(value)["findings"] if entry["code"] == "invalid_delta"}
        self.assertEqual(subjects, {"p1", "claim", "accountant_application", "accountant_budget", "composition"})

    def test_untyped_private_log_cannot_be_laundered_as_accounted(self):
        value = scoped()
        view(value, "public", "log")["treatment"] = "accounted_release"
        value["releases"][0]["item"] = "log"
        value["limitations"] = ["invented metadata marker"]
        report = assess(value)
        self.assertIn("release_class_mismatch", {item["code"] for item in report["findings"]})
        self.assertNotIn(b"invented metadata marker", canonical(report))

    def test_live_observer_scope_requires_complete_declarations(self):
        value = scoped()
        value["views"] = [entry for entry in value["views"] if entry["observer"] != "network"]
        self.assertIn("unclassified_view", reasons(value))
        # Supplying only secure aggregation still cannot substantiate the DP claim.
        value["claim"]["mechanism"] = None
        value["claim"]["basis"] = ["secure_aggregation"]
        self.assertIn("aggregation_is_not_differential_privacy", reasons(value))
