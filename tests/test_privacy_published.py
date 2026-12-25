"""Recalculating published accounting and coalitions, on a synthetic record in Core's format (#28)."""

from collections.abc import Callable
from fractions import Fraction
from itertools import product
from typing import Any

from support import ContractTest, copy

from privacy.__main__ import sharing
from privacy.published import coalitions, exact, report, within

# Sensitivity 3 and p = 9/10: 3 * (10 - 9) / 9 = 1/3 for each application.
MECHANISM: dict[str, Any] = {
    "version": "synthetic-v1",
    "results": {"sensitivity_used": 3, "profiles": [
        {"epsilon_cap": "1", "a": 9, "b": 10, "epsilon_upper": "1/3",
         "p_abs_noise_at_most_half_denominator": {"3": "14/95"}},
    ]},
}
ACCOUNTING: dict[str, Any] = {
    "mechanism_version": "synthetic-v1",
    "classification": [
        {"observer": "public", "item": "model", "today": "explicitly-unprotected", "target": "accounted-release"},
        {"observer": "auditor", "item": "sum", "today": "explicitly-unprotected", "target": "explicitly-unprotected"},
    ],
    "results": {
        "sensitivity_used": 3, "classified_views": 2,
        "counts": {"today": {"explicitly-unprotected": 2, "accounted-release": 0},
                   "target": {"explicitly-unprotected": 1, "accounted-release": 1}},
        "no_unprotected_view_today": {"public": False, "auditor": False},
        "no_unprotected_view_target": {"public": True, "auditor": False},
        "scenario": {
            "epsilon_cap_per_round": "1", "charged_epsilon_per_reservation": "1/3", "budget": "2/3",
            "steps": [["r1 reservation charged", "recorded"], ["r1 model released", "recorded"],
                      ["r1 identical redelivery", "recorded"], ["r2 reservation charged", "recorded"],
                      ["r2 aborted (synthetic)", "recorded"], ["r3 retry reservation", "refused: exhausted"]],
            "epsilon_spent": "2/3",
        },
    },
}
SHARING = {"weights": [1, 2], "recipients": 2, "threshold": 2}
RUNTIME: dict[str, Any] = {
    "assumptions": ["Synthetic.", "Threshold 2 of 2, fixed weights 1, 2, one round."],
    "changed_since_v1": [{"observer": "auditor", "item": "sum"}, {"observer": "client", "item": "log"}],
    "coalitions": {"minimal": coalitions(**SHARING)},
}
Edit = Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], object]


class Published(ContractTest):
    def wrong(self, edit: Edit | None = None) -> list[str]:
        values = copy(ACCOUNTING), copy(MECHANISM), copy(RUNTIME)
        if edit:
            edit(*values)
        return [item["check"] for item in report(*values, **SHARING)["disagreements"]]

    def test_the_unbroken_record_agrees_and_its_scope_is_named(self) -> None:
        self.assertEqual(self.wrong(), [])
        found = report(ACCOUNTING, MECHANISM, RUNTIME, **SHARING)["scope"]
        self.assertEqual(found["today"], {"accounted": [], "accounted_but_exposed": []})
        self.assertEqual(found["target"]["accounted"], ["public"])
        self.assertEqual(found["gaps"], ["changed_view_not_classified: client/log",
                                         "classified_before_the_runtime_changed: auditor/sum", "delta_not_stated"])
        self.assertEqual(report(ACCOUNTING, MECHANISM, None)["coalitions"], "not_published")

    def test_a_charge_does_not_cover_an_observer_who_sees_the_clean_value(self) -> None:
        value = copy(ACCOUNTING)
        value["classification"].append({"observer": "public", "item": "timing", "today": "explicitly-unprotected",
                                        "target": "explicitly-unprotected"})
        self.assertEqual(report(value, MECHANISM, None)["scope"]["target"],
                         {"accounted": [], "accounted_but_exposed": ["public"]})

    def test_every_wrong_number_is_found(self) -> None:
        def step(number: int, **new: str) -> Edit:
            def change(a: dict[str, Any], m: dict[str, Any], r: dict[str, Any]) -> None:
                row = a["results"]["scenario"]["steps"][number]
                row[:] = [new.get("label", row[0]), new.get("result", row[1])]
            return change

        cases: list[tuple[str, Edit]] = [
            ("epsilon_upper/1", lambda a, m, r: m["results"]["profiles"][0].update(epsilon_upper="1/4")),
            ("epsilon_covers_theorem/1", lambda a, m, r: m["results"]["profiles"][0].update(epsilon_upper="3/10")),
            ("epsilon_within_cap/1/4", lambda a, m, r: m["results"]["profiles"][0].update(epsilon_cap="1/4")),
            ("accuracy/1/3", lambda a, m, r: m["results"]["profiles"][0].update(
                p_abs_noise_at_most_half_denominator={"3": "3/19"})),
            ("mechanism_version", lambda a, m, r: a.update(mechanism_version="older")),
            ("sensitivity", lambda a, m, r: a["results"].update(sensitivity_used=2)),
            ("charge_per_reservation", lambda a, m, r: a["results"]["scenario"].update(charged_epsilon_per_reservation="1/6")),
            ("epsilon_spent", lambda a, m, r: a["results"]["scenario"].update(epsilon_spent="1/3")),
            ("step/6", step(5, result="recorded")),
            ("step/1", lambda a, m, r: a["results"]["scenario"]["steps"].pop(0)),
            ("classified_views", lambda a, m, r: a["classification"].pop()),
            ("counts/target", lambda a, m, r: a["results"]["counts"]["target"].update({"accounted-release": 2})),
            ("no_unprotected_view/today", lambda a, m, r: a["results"]["no_unprotected_view_today"].update(auditor=True)),
            ("coalitions/u1", lambda a, m, r: r["coalitions"]["minimal"]["u1"].pop()),
            ("coalitions/S", lambda a, m, r: r["coalitions"]["minimal"].pop("S")),
        ]
        for name, edit in cases:
            with self.subTest(name):
                self.assertIn(name, self.wrong(edit))
        self.refused("unknown_accounting_step", self.wrong, step(1, label="r1 quietly forgotten"))

    def test_numbers_must_be_exact(self) -> None:
        self.assertEqual((exact("6520/6521"), exact("0")), (Fraction(6520, 6521), 0))
        for value in ("0.999", "1e3", "-1", "01", "1/0", " 1", "1/2\n", 1, 1.0, None, True):
            with self.subTest(value=value):
                self.refused("number_not_exact", exact, value)
        for value in ("2/4", "3/1"):
            self.refused("number_not_reduced", exact, value)

    def test_noise_law_sums_to_one(self) -> None:
        self.assertEqual(within(1, 2, 0), Fraction(1, 3))
        self.assertEqual(1 - within(1, 2, 10), Fraction(2, 3) * Fraction(1, 2**10))

    def test_coalitions_against_every_possible_input(self) -> None:
        """Enumerate all inputs in a small field, so that the linear algebra is not its own judge."""
        q, weights = 5, (1, 2)
        roles = {
            **{f"client-{i + 1}": lambda u, r, i=i: (u[i], r[i]) for i in range(2)},
            **{f"recipient-{j}": lambda u, r, j=j: tuple((u[i] + r[i] * j) % q for i in range(2)) for j in (1, 2)},
            **{name: lambda u, r: tuple(sum(w * x for w, x in zip(weights, v, strict=True)) % q for v in (u, r))
               for name in ("coordinator", "authority", "auditor")},
        }
        targets = {"S": lambda u: (u[0] + 2 * u[1]) % q, "u1": lambda u: u[0], "u2": lambda u: u[1]}
        inputs = [((a, b), (c, d)) for a, b, c, d in product(range(q), repeat=4)]
        names = sorted(roles)
        found = coalitions(**SHARING)
        for bits in range(1, 1 << len(names)):
            group = {name for k, name in enumerate(names) if bits >> k & 1}
            for target, value in targets.items():
                seen: dict[Any, int] = {}
                fixed = all(
                    seen.setdefault(tuple(roles[n](u, r) for n in sorted(group)), value(u)) == value(u) for u, r in inputs
                )
                self.assertEqual(fixed, any(set(small) <= group for small in found[target]), (group, target))

    def test_sharing_parameters(self) -> None:
        profile = {"roles": {"release_threshold": 2, "aggregation_recipients": 2, "training_clients": 2}}
        self.assertEqual(sharing(RUNTIME, profile), SHARING)
        for key in profile["roles"]:
            changed = copy(profile)
            changed["roles"][key] = 3
            self.refused("sharing_parameters", sharing, RUNTIME, changed)
        self.refused("sharing_parameters", sharing, {"assumptions": ["Weights vary."]}, profile)
        for bad in ({"threshold": 1}, {"threshold": 3}, {"weights": []}, {"weights": [1, 0]}, {"recipients": 9}):
            self.refused("sharing_parameters", coalitions, **{**SHARING, **bad})
