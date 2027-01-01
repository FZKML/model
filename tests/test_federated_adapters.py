"""Check exact adapter mathematics and keep unapproved study plans inactive."""

from dataclasses import replace
from fractions import Fraction

from experiments import problems
from federated_adapter_support import ARMS, Round, SITES, Update, evaluate, report, seeded, study_registrations
from fzkml_common import verify
from support import ContractTest, digest


class FederatedAdapters(ContractTest):
    def test_seeded_regression_preserves_disagreement_and_inapplicability(self):
        value = report()
        self.assertEqual(value["cases"], 48)
        self.assertEqual(value["independent_acceptance"], "NOT_OBTAINED")
        self.assertEqual(value["counts"], {
            "stacking_agrees": 48, "shared_agrees": 12, "naive_agrees": 12, "naive_differs": 12,
            "naive_inapplicable": 24, "heterogeneous_rank": 24, "partial_participation": 12,
            "zero_update": 8, "unequal_weight": 46,
        })
        self.assertEqual(len(set(value["study_registrations"])), len(ARMS))

    def test_scalar_counterexample_includes_weight_rank_and_alpha(self):
        plan = Round(1, (1, 1, 1), SITES[:2], rows=1, columns=1)
        updates = (Update(SITES[0], 1, 1, 1, 2, ((1,),), ((3,),)),
                   Update(SITES[1], 1, 1, 3, 1, ((5,),), ((1,),)))
        value = evaluate(plan, updates)
        # Weighted represented updates: (1*2*1*3 + 3*1*5*1) / 4.
        self.assertEqual(value["dense"], ((Fraction(21, 4),),))
        self.assertEqual(value["stacked"], value["dense"])
        self.assertEqual(value["naive"], ((Fraction(51, 8),),))
        self.assertIsNone(value["shared"])
        self.assertEqual(evaluate(plan, updates[::-1]), value)

    def test_shared_factor_and_zero_update_preserve_exact_weighting(self):
        plan = Round(1, (1, 1, 1), SITES[:2], rows=1, columns=1)
        updates = (Update(SITES[0], 1, 1, 2, 1, ((0,),), ((2,),)),
                   Update(SITES[1], 1, 1, 1, 2, ((3,),), ((2,),)))
        value = evaluate(plan, updates)
        self.assertEqual(value["stacked"], ((4,),))
        self.assertEqual(value["shared"], value["dense"])
        self.assertEqual(value["sent_scalars_by_site"], dict.fromkeys(SITES[:2], 2))
        self.assertEqual(value["stacked_rank_bound"], 2)

    def test_wrong_base_round_target_rank_shape_and_participants_are_refused(self):
        plan, (first, *others) = seeded(1)
        for changes, reason in (
            ({"base": digest("a")}, "adapter_base_mismatch"), ({"target": "other.weight"}, "adapter_target_mismatch"),
            ({"round": plan.index - 1}, "adapter_round_mismatch"), ({"rank": 3}, "adapter_rank_mismatch"),
            ({"right": ((0,),)}, "adapter_shape_or_component_mismatch"),
            ({"left": ((True, 1),) * plan.rows}, "adapter_shape_or_component_mismatch"),
            ({"left": ((9, 1),) * plan.rows}, "adapter_shape_or_component_mismatch"),
            ({"alpha": 0}, "invalid_adapter_scale_or_weight"), ({"weight": -1}, "invalid_adapter_scale_or_weight"),
        ):
            with self.subTest(reason=reason):
                self.refused(reason, evaluate, plan, (replace(first, **changes), *others))
        self.refused("adapter_site_mismatch", evaluate, plan, (first, first, *others[1:]))
        self.refused("adapter_site_mismatch", evaluate, plan, tuple(others))
        self.refused("adapter_no_updates", evaluate, plan, ())
        self.refused("invalid_adapter_round", evaluate, replace(plan, rows=0), (first, *others))

    def test_all_study_arms_use_sealed_matched_proposals(self):
        for record, (baseline, treatment) in zip(study_registrations(), ARMS, strict=True):
            value = verify(record)
            item = value["payload"]
            self.assertEqual(value["envelope"]["decision"]["outcome"], "NO_DECISION")
            self.assertEqual(problems(item), ["registration_not_approved"])
            self.assertEqual([arm["id"] for arm in item["arms"]], [baseline, treatment])
            self.assertEqual(item["factor"], ["aggregation"])
            self.assertEqual({endpoint["id"] for endpoint in item["endpoints"]},
                             {"error", "accuracy", "retention", "convergence", "wire-bytes", "peak-memory"})
