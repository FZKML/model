"""Privacy cases: observer coverage, releases, retries and contradictory assumptions (#28)."""

import json
import math
from collections.abc import Callable
from fractions import Fraction

from support import ACTOR, NOW, ContractTest, copy, digest
from toy_privacy import case, view

from fzkml_common import seal
from privacy import REQUIRED_ROLES, assess, findings, log_ratio_upper, seal_assessment
from privacy import core

Edit = Callable[[dict], object]


def codes(edit: Edit | None = None) -> set[str]:
    value = case()
    if edit:
        edit(value)
    return {code for code, _ in findings(value)}


def mechanism(value: dict) -> dict:
    return value["claim"]["mechanism"]


def accountant(value: dict) -> dict:
    return value["claim"]["accountant"]


class Privacy(ContractTest):
    def expect(self, code: str, edit: Edit) -> None:
        with self.subTest(code=code):
            self.assertIn(code, codes(edit))

    def test_the_unbroken_case_is_consistent_and_never_accepted(self) -> None:
        self.assertEqual(codes(), set())
        record = seal(
            kind="observer.case", subject_id="synthetic:privacy:1", payload=case(),
            purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
        )
        result = seal_assessment(record, actor=ACTOR, created_at=NOW)
        self.assertEqual(result["payload"]["status"], "consistent")
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertIn("independent_privacy_review", result["payload"]["conditions"])
        # Three reservations, one of them aborted, are all spent.
        self.assertEqual(result["payload"]["spent"][0]["epsilon"], {"num": 321, "den": 200})
        self.refused("wrong_kind", seal_assessment, result, actor=ACTOR, created_at=NOW)

    def test_every_missing_observer_class_is_reported(self) -> None:
        for role in REQUIRED_ROLES:
            def drop(value: dict, role: str = role) -> None:
                gone = {o["id"] for o in value["observers"] if o["role"] == role}
                value["observers"] = [
                    o for o in value["observers"] if o["id"] not in gone and not gone & set(o["members"])
                ]
                kept = {o["id"] for o in value["observers"]}
                value["views"] = [v for v in value["views"] if v["observer"] in kept]
                claim = value["claim"]
                for names in (claim["observers"], claim["audience"], claim["mechanism"]["abort"]["visible_to"], *(r["audience"] for r in value["releases"])):
                    names[:] = [name for name in names if name in kept]
                value["observations"] = [o for o in value["observations"] if o["observer"] in kept]
                claim["mechanism"]["noise"]["added_by"] = "public" if role == "operator" else "operator"
                value["releases"] = [r for r in value["releases"] if r["audience"]]

            with self.subTest(role=role):
                value = case()
                drop(value)
                self.assertIn(("missing_observer_class", role), findings(value))

    def test_an_unstated_view_is_not_assumed_harmless(self) -> None:
        value = case()
        value["views"].remove(view(value, "network", "log"))
        self.assertEqual(findings(value), [("unclassified_view", "network/log")])
        self.assertEqual(assess(value)["status"], "incomplete")

    def test_aggregation_alone_is_never_differential_privacy(self) -> None:
        def only_aggregation(value: dict) -> None:
            value["claim"].update(basis=["secure_aggregation"], mechanism=None, accountant=None)

        self.expect("aggregation_is_not_differential_privacy", only_aggregation)
        # Naming the mechanism in the basis without describing it changes nothing.
        self.expect("aggregation_is_not_differential_privacy", lambda v: v["claim"].update(mechanism=None))
        self.expect("aggregation_is_not_differential_privacy", lambda v: v["claim"].update(basis=["secure_aggregation"]))

    def test_a_clean_canary_scan_establishes_nothing(self) -> None:
        def canary(value: dict) -> None:
            value["claim"].update(kind="confidentiality", basis=["canary_scan"])

        self.expect("canary_scan_establishes_nothing", canary)
        self.expect("confidentiality_without_argument", canary)

    def test_views(self) -> None:
        def pool(value: dict) -> None:
            view(value, "two-recipients", "clean-sum")["treatment"] = "computationally_hidden"

        self.expect("threshold_reached", pool)
        self.expect("threshold_reached", lambda v: view(v, "coordinator", "share").update(treatment="computationally_hidden", shares=["s1", "s2"]))
        self.expect("coalition_view_understated", lambda v: view(v, "network", "log").update(treatment="explicitly_unprotected"))
        self.expect("unprotected_view", lambda v: view(v, "coordinator", "log").update(treatment="explicitly_unprotected"))
        self.expect("unprotected_view", lambda v: view(v, "coordinator", "log").update(treatment="unknown"))
        self.expect("unprotected_view", lambda v: v["claim"]["observers"].append("two-recipients"))
        self.expect("view_contradicts_itself", lambda v: view(v, "network", "share").update(shares=["s1"]))

    def test_a_coalition_of_coalitions_is_the_same_people(self) -> None:
        def group(value: dict, name: str, members: list[str]) -> None:
            value["observers"].append({"id": name, "role": "coalition", "members": members})
            for item in value["items"]:
                treatment = "accounted_release" if item["id"] == "model" else "computationally_hidden"
                value["views"].append({"observer": name, "item": item["id"], "treatment": treatment, "shares": []})

        value = case()
        value["items"][2]["reconstructed_from"]["threshold"] = 3
        value["observers"].append({"id": "recipient-3", "role": "recipient", "members": []})
        for item in value["items"]:
            value["views"].append({**view(value, "recipient-1", item["id"]), "observer": "recipient-3"})
        view(value, "recipient-3", "share")["shares"] = ["s3"]
        for name in ("share", "clean-sum"):
            view(value, "two-recipients", name)["treatment"] = "computationally_hidden"
        value["releases"][0]["audience"].append("recipient-3")
        value["claim"]["audience"].append("recipient-3")
        for members in (["recipient-1", "recipient-2", "recipient-3"], ["two-recipients", "recipient-3"]):
            tried = copy(value)
            group(tried, "all-three", members)
            result = assess(tried)
            self.assertIn({"code": "threshold_reached", "subject": "all-three/clean-sum"}, result["findings"])
        loop = copy(value)
        group(loop, "all-three", ["two-recipients", "recipient-3"])
        next(o for o in loop["observers"] if o["id"] == "two-recipients")["members"].append("all-three")
        result = assess(loop)
        self.assertEqual(result["status"], "refused")
        self.assertIn("coalition_contains_itself", {item["code"] for item in result["findings"]})

    def test_a_member_of_a_nested_coalition_adds_the_noise(self) -> None:
        value = case()
        value["observers"] += [
            {"id": "inner", "role": "coalition", "members": ["operator", "network"]},
            {"id": "outer", "role": "coalition", "members": ["inner", "public"]},
        ]
        value["claim"]["observers"].append("outer")
        codes = {item["code"] for item in assess(value)["findings"]}
        self.assertTrue(any(code.startswith("noise_") for code in codes), codes)

    def test_an_altered_case_is_not_assessed(self) -> None:
        record = seal(
            kind="observer.case", subject_id="synthetic:case", payload=case(), purpose="synthetic_test",
            actor=ACTOR, policy_epoch=0, created_at=NOW,
        )
        record["payload"]["views"].pop()
        self.refused("digest_mismatch", seal_assessment, record, actor=ACTOR, created_at=NOW)

    def test_an_unclaimed_coalition_is_still_shown(self) -> None:
        rows = {row["observer"]: row for row in assess(case())["matrix"]}
        self.assertEqual(rows["recipient-1"]["unprotected_with"], ["two-recipients"])
        self.assertEqual(rows["two-recipients"]["exposed"], ["clean-sum", "share"])

    def test_releases(self) -> None:
        def extra(**changes: object) -> Edit:
            return lambda v: v["releases"].append({**v["releases"][0], "id": "x", **changes})

        self.expect("omitted_release", lambda v: v["observations"].append({"observer": "public", "item": "model", "payload": digest("9")}))
        self.expect("omitted_release", lambda v: [r["audience"].remove("network") for r in v["releases"] if "network" in r["audience"]])
        self.expect("audience_changed", lambda v: v["claim"]["audience"].remove("public"))
        self.expect("audience_changed", lambda v: v["releases"][2]["audience"].remove("coordinator"))
        self.expect("unaccounted_release", extra(reservation=None))
        self.expect("unaccounted_release", extra(reservation="p9"))
        self.expect("unaccounted_release", extra(payload=digest("3")))
        self.expect("release_without_released_reservation", extra(reservation="p2"))
        self.expect("charged_after_release", lambda v: v["reservations"][0].update(sequence=2))
        self.expect("undeclared_observation", lambda v: v["observations"].append({"observer": "network", "item": "witness", "payload": digest("9")}))

    def test_retries_and_aborts(self) -> None:
        self.expect("unaccounted_retry", lambda v: v["rounds"][0].update(attempts=2))
        self.expect("unaccounted_retry", lambda v: v["reservations"].pop(1))
        self.expect("unaccounted_retry", lambda v: v["reservations"][1].update(attempt=2))
        self.expect("unknown_round", lambda v: v["rounds"].pop())
        self.expect("aborted_charge_refunded", lambda v: v["reservations"][1].update(epsilon={"num": 0, "den": 1}))
        self.expect("undercharged", lambda v: v["reservations"][0].update(epsilon={"num": 1, "den": 2}))
        self.expect("entropy_reused", lambda v: v["reservations"][2].update(entropy="e2"))
        self.expect("data_dependent_abort", lambda v: mechanism(v)["abort"].update(depends_on_private_data=True))

    def test_contradictory_assumptions(self) -> None:
        poisson = {"scheme": "poisson", "rate": {"num": 1, "den": 2}, "secret": True}
        edits: list[tuple[str, Edit]] = [
            ("inconsistent_sampling", lambda v: accountant(v).update(sampling=poisson)),
            ("inconsistent_sampling", lambda v: (accountant(v).update(sampling=poisson), mechanism(v).update(sampling=poisson))),
            ("inconsistent_sampling", lambda v: mechanism(v)["sampling"].update(rate={"num": 1, "den": 2})),
            ("inconsistent_sampling", lambda v: mechanism(v).update(sampling={**poisson, "rate": {"num": 3, "den": 2}})),
            ("amplification_unsupported", lambda v: mechanism(v).update(sampling={**poisson, "secret": False})),
            ("inconsistent_adjacency", lambda v: accountant(v).update(adjacency="add_remove")),
            ("inconsistent_adjacency", lambda v: mechanism(v)["sensitivity"].update(adjacency="add_remove")),
            ("contributions_not_bounded", lambda v: mechanism(v).update(unit="person", max_contributions=None)),
            ("sensitivity_not_derived", lambda v: mechanism(v)["sensitivity"].update(derivation=None)),
            ("clipping_not_enforced", lambda v: mechanism(v)["clipping"].update(enforced_by="assumed")),
            ("clipping_not_enforced", lambda v: mechanism(v)["clipping"].update(bound=None)),
            ("noise_undercalibrated", lambda v: mechanism(v)["noise"].update(calibrated_to=3)),
            ("noise_support_truncated", lambda v: mechanism(v)["noise"].update(truncated=True)),
            ("finite_arithmetic_unsupported", lambda v: mechanism(v)["noise"].update(arithmetic="floating_point")),
            ("theorem_not_modelled", lambda v: mechanism(v)["noise"].update(family="discrete_gaussian")),
            ("theorem_not_modelled", lambda v: accountant(v).update(composition="other")),
            ("noise_parameters", lambda v: mechanism(v)["noise"].update(a=8)),
            ("noise_adder_claimed", lambda v: mechanism(v)["noise"].update(added_by="coordinator")),
            ("noise_adder_view_understated", lambda v: view(v, "operator", "clean-sum").update(treatment="not_visible")),
            ("entropy_not_secret", lambda v: mechanism(v)["entropy"].update(source="public_seed")),
            ("no_honest_noise", lambda v: mechanism(v)["entropy"].update(honest_shares=0)),
            ("noise_redrawn", lambda v: mechanism(v)["entropy"].update(redraw=True)),
            ("charged_after_release", lambda v: accountant(v).update(timing="release")),
            ("epsilon_below_mechanism", lambda v: accountant(v).update(epsilon_per_application={"num": 534, "den": 1000})),
            ("budget_exceeded", lambda v: accountant(v).update(epsilon_budget={"num": 1, "den": 1})),
            ("claim_below_spend", lambda v: v["claim"].update(epsilon={"num": 1, "den": 1})),
            ("claim_without_parameters", lambda v: v["claim"].update(epsilon=None)),
            ("claim_without_observers", lambda v: v["claim"].update(observers=[])),
        ]
        for code, edit in edits:
            self.expect(code, edit)

    def test_an_unmodelled_theorem_is_incomplete_not_refused(self) -> None:
        value = case()
        mechanism(value)["noise"]["family"] = "discrete_gaussian"
        self.assertEqual(assess(value)["status"], "incomplete")

    def test_broken_references_stop_the_assessment(self) -> None:
        edits: list[tuple[str, Edit]] = [
            ("duplicate_id", lambda v: v["items"].append(v["items"][0])),
            ("duplicate_view", lambda v: v["views"].append(v["views"][0])),
            ("unknown_observer", lambda v: v["claim"]["observers"].append("nobody")),
            ("unknown_observer", lambda v: mechanism(v)["noise"].update(added_by="nobody")),
            ("unknown_item", lambda v: v["items"][2]["reconstructed_from"].update(item="nothing")),
            ("coalition_members", lambda v: v["observers"][-1].update(members=["network"])),
            ("coalition_members", lambda v: v["observers"][0].update(members=["network", "public"])),
        ]
        for code, edit in edits:
            with self.subTest(code=code):
                value = case()
                edit(value)
                result = assess(value)
                self.assertIn(code, {item["code"] for item in result["findings"]})
                self.assertEqual(result["status"], "refused")

    def test_log_bound_is_above_and_close(self) -> None:
        for a, b in ((7, 8), (1, 2), (65210, 65536), (1, 100)):
            gap = float(log_ratio_upper(a, b)) - math.log(b / a)
            self.assertGreaterEqual(gap, -1e-12)
            self.assertLess(gap, 0.5 if (a, b) == (1, 100) else 1e-9)
        self.assertLess(log_ratio_upper(65210, 65536), Fraction(65536 - 65210, 65210))

    def test_core_adapter_reports_what_the_table_leaves_out(self) -> None:
        files = {
            core.TABLE: {
                "items": [{"id": "weighted-sum", "class": "coordinator-view"}, {"id": "aggregate-share", "class": "coordinator-view"}],
                "views": [{"observer": "coordinator", "item": "aggregate-share", "access": "all"}, {"observer": "recipient-j", "item": "weighted-sum", "access": "none alone"}],
                "limitations": ["Synthetic."],
            },
            core.CLASSES: {"classification": [
                {"observer": "coordinator", "item": "aggregate-share", "today": "explicitly-unprotected", "target": "explicitly-unprotected"},
                {"observer": "coordinator", "item": "weighted-sum", "today": "explicitly-unprotected", "target": "post-processing"},
                {"observer": "recipient-j", "item": "aggregate-share", "today": "computationally-hidden", "target": "computationally-hidden"},
            ]},
        }

        def read(path: str) -> bytes:
            return json.dumps(files[path]).encode()

        today = assess(core.load("0" * 40, read))
        self.assertEqual(today["status"], "incomplete")
        missing = {f["subject"] for f in today["findings"] if f["code"] == "missing_observer_class"}
        self.assertEqual(missing, set(REQUIRED_ROLES) - {"coordinator", "recipient"})
        # Hiding the sum on paper does not help someone who still holds two shares.
        target = {(f["code"], f["subject"]) for f in assess(core.load("0" * 40, read, "target"))["findings"]}
        self.assertIn(("threshold_reached", "coordinator/weighted-sum"), target)
        self.refused("unknown_design", core.load, "0" * 40, read, "tomorrow")
