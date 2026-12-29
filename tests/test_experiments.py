import unittest
from fractions import Fraction

import toy_experiments as toy
import toy_privacy
import toy_reproduction
from support import ACTOR, NOW, ContractTest, copy, digest

from experiments import amendments, analyse, check_claim, interval, problems, seal_card
from fzkml_common import payload_digest, seal, verify
from privacy import assess
from reproduction import compare


def card(item=None, runs=None, **options):  # type: ignore[no-untyped-def]
    item = item or toy.registration()
    return analyse(item, toy.runs(item) if runs is None else runs, at=options.pop("at", NOW), **options)


def events(found: dict) -> set[tuple[str, str]]:
    return {(entry["event"], entry["reason"]) for entry in found["ledger"]}


class Registrations(ContractTest):
    def test_sound(self) -> None:
        self.assertEqual(problems(toy.registration()), [])

    def test_defects_that_no_result_repairs(self) -> None:
        def setting(arm, name, value):  # type: ignore[no-untyped-def]
            def edit(item):  # type: ignore[no-untyped-def]
                next(s for s in item["arms"][arm]["settings"] if s["name"] == name)["value"] = value
            return edit

        for edit, code in (
            (lambda i: i["cells"][-1].update(members=i["cells"][0]["members"]), "split_overlap"),
            (lambda i: i["cells"][1].update(members=i["cells"][0]["members"]), "records_counted_twice"),
            (lambda i: i["population"].update(split_unit="record"), "split_unit_allows_leakage"),
            (lambda i: i["population"]["time"]["train"].update(until="2029-07-02T00:00:00Z"), "training_time_reaches_test_time"),
            (lambda i: i["cells"][0].update(site="site-x"), "cell_outside_population"),
            (lambda i: i["cells"][0].update(site="site-d"), "cell_outside_population"),
            (lambda i: i["population"].update(missing_sites=[]), "site_not_evaluated"),
            (lambda i: [c.update(split="train") for c in i["cells"]], "split_missing"),
            (lambda i: i["subgroups"].pop(), "subgroup_not_registered"),
            (lambda i: i["subgroups"][0].update(minimum_records=31), "subgroup_too_small"),
            (setting(1, "optimizer", "adam"), "baseline_not_matched"),
            (setting(1, "tuning_budget", "large"), "baseline_not_matched"),
            (setting(1, "objective", "absolute-loss"), "objectives_differ"),
            (setting(1, "aggregation", "local"), "factor_does_not_vary"),
            (lambda i: i["arms"][0]["settings"].pop(), "setting_not_declared"),
            (lambda i: i["federation"].update(clients_per_round=4), "more_clients_than_sites"),
            (lambda i: i.update(approval=None), "registration_not_approved"),
        ):
            item = toy.registration()
            edit(item)
            with self.subTest(code=code):
                self.assertIn(code, problems(item))
                found = card(item)
                # The estimates are kept, but there is no finding.
                self.assertEqual((found["status"], found["finding"]), ("invalid", "none"))
                self.assertIn(code, found["problems"])
        item = toy.registration()
        setting(1, "objective", "absolute-loss")(item)
        item["factor"].append("objective")
        self.assertIn("objectives_differ", problems(item))

    def test_contradictions(self) -> None:
        for edit, code in (
            (lambda i: i["endpoints"][1].update(primary=True), "primary_endpoint_mismatch"),
            (lambda i: i["arms"][1].update(role="baseline"), "arms_mismatch"),
            (lambda i: i["arms"][1].update(id="local"), "duplicate_id"),
            (lambda i: i["analysis"].update(minimum_pairs=9), "too_few_seeds"),
            (lambda i: i["analysis"].update(error={"num": 1, "den": 1}), "invalid_error_rate"),
            (lambda i: i["analysis"].update(stopping="when_significant"), "schema_violation"),
            (lambda i: i["federation"].update(dropout={"num": 2, "den": 1}), "invalid_dropout"),
            (lambda i: i.update(limitations=[]), "schema_violation"),
            (lambda i: i.update(synthetic=False), "schema_violation"),
        ):
            item = toy.registration()
            edit(item)
            self.refused(code, problems, item)


class Findings(ContractTest):
    def test_interval(self) -> None:
        options = {"resamples": 1000, "seed": 1, "error": Fraction(1, 20)}
        self.assertEqual(interval([5, 5, 5], **options), (5, 5, 5))
        middle, low, high = interval([1, 2, 3, 4], **options)
        self.assertEqual((middle, low, high), interval([1, 2, 3, 4], **options)[:3])
        self.assertTrue(1 <= low < middle == Fraction(5, 2) < high <= 4)
        # Fixed forever: a different value means that old cards no longer replay.
        self.assertEqual((low, high), (Fraction(3, 2), Fraction(7, 2)))

    def test_supported_null_and_adverse_results_all_appear(self) -> None:
        item = toy.registration()
        for gain, finding in ((20, "supported"), (1, "not_shown"), (-20, "worse")):
            found = card(item, toy.runs(item, gain))
            self.assertEqual((found["finding"], found["status"], found["standing"]), (finding, "analysed", "confirmatory"))
            self.assertEqual(found["learning_validity_review"], "NOT_OBTAINED")
            self.assertEqual(len(found["estimates"]), 12)  # Two endpoints, everywhere.
            main = next(e for e in found["estimates"] if e["endpoint"] == "error" and e["scope"]["kind"] == "all")
            self.assertEqual((main["planned_pairs"], main["complete_pairs"], main["records"]), (8, 8, 60))
            self.assertGreater(main["difference"]["num"] * gain, 0 if gain != 1 else -1)

    def test_not_worse(self) -> None:
        item = toy.registration()
        item["hypothesis"].update(kind="not_worse", margin=5)
        for gain, finding in ((1, "supported"), (-4, "not_shown"), (-20, "worse")):
            self.assertEqual(card(item, toy.runs(item, gain))["finding"], finding)

    def test_a_subgroup_that_loses(self) -> None:
        item = toy.registration()
        found = card(item, toy.runs(item, 20, group_2=-20))
        self.assertEqual(found["finding"], "supported")
        self.assertIn("subgroup_loss_shown", found["problems"])
        self.assertIn("subgroup_loss_not_ruled_out", card(item, toy.runs(item, 20, group_2=-4))["problems"])

    def test_failures_keep_their_place_and_cost(self) -> None:
        item = toy.registration()
        runs = toy.runs(item)
        lost = toy.failed(item, "federated", 7)
        found = card(item, [*runs[:-1], lost])
        self.assertEqual(found["finding"], "incomplete")
        self.assertEqual(found["pairs"], {"planned": 8, "complete": 7, "missing": 1, "excluded": 0})
        self.assertIn(("failed", "out_of_memory"), events(found))
        # A planned retry repairs the pair. Its cost adds up.
        found = card(item, [*runs[:-1], lost, {**runs[-1], "attempt": 2}])
        self.assertEqual((found["finding"], found["problems"]), ("supported", []))
        self.assertEqual((found["cost"][1]["runs"], found["cost"][1]["seconds"]), (9, 540))
        self.assertIn(("failed", "out_of_memory"), events(found))
        # Too few pairs give no estimate, whatever their values.
        self.assertEqual(card(item, [r for r in runs if r["seed"] < 4])["finding"], "not_estimable")
        self.assertIn(("absent", "planned_run_missing"), events(card(item, runs[:-1])))
        self.assertEqual(card(item, [])["finding"], "not_estimable")

    def test_hidden_and_repeated_attempts(self) -> None:
        item = toy.registration()
        runs = toy.runs(item)
        for extra, code in (
            ([*runs[:-1], {**runs[-1], "attempt": 2}], "attempt_omitted"),
            ([*runs, toy.run(item, "federated", 7, 90, attempt=2)], "repeated_after_success"),
        ):
            found = card(item, extra)
            self.assertEqual(found["finding"], "incomplete")
            self.assertIn(code, found["problems"])

    def test_removing_the_runs_that_lost(self) -> None:
        item = toy.registration()
        self.assertEqual(card(item, self.losing(item))["finding"], "not_shown")
        # Exclude them on one arm, for a registered reason.
        found = card(item, [
            {**r, "exclusion": "generator_fault"} if r["arm"] == "federated" and r["seed"] >= 6 else r
            for r in self.losing(item)
        ])
        self.assertEqual(found["finding"], "incomplete")
        self.assertIn("depends_on_removed_runs", found["problems"])
        # Withdraw them and try again.
        lost = [r for r in self.losing(item) if r["arm"] == "federated" and r["seed"] >= 6]
        again = [toy.run(item, "federated", r["seed"], 20, attempt=2) for r in lost]
        withdrawals = [
            {"schema_version": "1.0.0", "subject": payload_digest(r), "kind": "run", "reason": "bug", "at": NOW} for r in lost
        ]
        found = card(item, [*self.losing(item), *again], withdrawals=withdrawals)
        self.assertEqual(found["finding"], "incomplete")
        self.assertLessEqual({"depends_on_removed_runs", "run_withdrawn"}, set(found["problems"]))
        # Stop them by hand and try again.
        stopped = [r for r in self.losing(item) if r not in lost]
        stopped += [toy.failed(item, "federated", r["seed"], status="aborted", failure="operator_stop") for r in lost]
        found = card(item, [*stopped, *again])
        self.assertEqual(found["finding"], "incomplete")
        self.assertIn("run_aborted_by_operator", found["problems"])
        # A withdrawal that changes nothing leaves the finding alone.
        runs = toy.runs(item)
        withdrawals[0]["subject"] = payload_digest(runs[-1])
        found = card(item, [*runs, toy.run(item, "federated", 7, 21, attempt=2)], withdrawals=withdrawals[:1])
        self.assertEqual((found["finding"], found["problems"]), ("supported", ["run_withdrawn"]))

    def test_removing_runs_does_not_hide_a_loss(self) -> None:
        item = toy.registration()
        runs = toy.runs(item, -20)
        self.assertEqual(card(item, runs)["finding"], "worse")
        lost = [r for r in runs if r["arm"] == "federated"][:4]
        again = [toy.run(item, "federated", r["seed"], 40, attempt=2) for r in lost]
        withdrawals = [
            {"schema_version": "1.0.0", "subject": payload_digest(r), "kind": "run", "reason": "bug", "at": NOW} for r in lost
        ]
        withdrawn = card(item, [*runs, *again], withdrawals=withdrawals)
        self.assertEqual(withdrawn["finding"], "incomplete")
        # Exclude some, for a registered reason, until too little is left to say.
        mixed = [toy.run(item, r["arm"], r["seed"], -60 if r["seed"] < 4 else 1) for r in runs]
        self.assertEqual(card(item, mixed)["finding"], "worse")
        for count, finding in ((3, "incomplete"), (4, "not_estimable")):
            excluded = card(item, [
                {**r, "exclusion": "generator_fault"} if r["arm"] == "federated" and r["seed"] < count
                else r
                for r in mixed
            ])
            self.assertEqual(excluded["finding"], finding)
            self.assertIn("depends_on_removed_runs", excluded["problems"])
        for found in (withdrawn, excluded):
            self.assertIn("depends_on_removed_runs", found["problems"])
            self.assertIn("subgroup_loss_before_removal", found["problems"])
            self.assertIn("finding_does_not_say_so", Claims().claim(item, found, direction="no_difference_shown"))

    def test_a_missing_pair_leaves_no_null_result(self) -> None:
        item = toy.registration()
        self.assertEqual(card(item, toy.runs(item, 1)[:-1])["finding"], "incomplete")
        self.assertEqual(card(item, toy.runs(item, -20)[:-1])["finding"], "worse")

    def losing(self, item):  # type: ignore[no-untyped-def]
        return [toy.run(item, arm, seed, 20 if seed < 6 else -100) for arm in ("local", "federated") for seed in toy.SEEDS]

    def test_the_remaining_refusals(self) -> None:
        item = toy.registration()
        results = toy.run(item, "local", 0)["results"]
        for change, code in (
            ({"results": [*results, results[0]]}, "result_repeated"),
            ({"results": [*results, {**results[1], "scope": {"kind": "site", "id": "site-x"}}]}, "scope_not_registered"),
        ):
            found = card(item, [*toy.runs(item)[1:], toy.run(item, "local", 0, **change)])
            self.assertIn(code, found["problems"])
            self.assertIn("pairs_missing", found["problems"])
        loose = copy(toy.run(item, "local", 0))
        loose["results"][0]["scope"]["id"] = "everyone"
        self.refused("scope_mismatch", card, item, [loose])
        self.refused("results_from_unfinished_run", card, item, [toy.failed(item, "local", 0, results=results)])
        item["approval"]["at"] = "2029-01-01T00:00:00Z"
        self.assertIn("approval_precedes_registration", problems(item))
        item["population"]["time"]["test"]["until"] = "2029-07-01T00:00:00Z"
        self.refused("empty_window", problems, item)

    def test_runs_that_do_not_fit_the_registration(self) -> None:
        item = toy.registration()

        def without(kind):  # type: ignore[no-untyped-def]
            return [r for r in toy.run(item, "federated", 7)["results"] if r["scope"]["kind"] != kind]

        results = toy.run(item, "federated", 7)["results"]
        for change, code in (
            ({"registration": digest("0")}, "registration_changed"),
            ({"started_at": "2030-01-01T03:00:00Z"}, "run_precedes_registration"),
            ({"finished_at": "2030-02-01T00:00:00Z"}, "run_in_the_future"),
            ({"attempt": 3}, "too_many_attempts"),
            ({"trained_cells": [*toy.TRAIN, toy.TEST[0]]}, "trained_on_holdout"),
            ({"trained_cells": [*toy.TRAIN, "elsewhere"]}, "training_population_mismatch"),
            ({"evaluated_cells": toy.TEST[1:]}, "evaluation_population_mismatch"),
            ({"cost": {"seconds": 301, "bytes": 0}}, "budget_exceeded"),
            ({"results": without("subgroup")}, "subgroup_omitted"),
            ({"results": without("site")}, "site_omitted"),
            ({"results": without("all")}, "endpoint_omitted"),
            ({"results": [{**r, "endpoint": "new"} for r in results]}, "endpoint_not_registered"),
            ({"results": [{**r, "records": 1} for r in results]}, "denominator_mismatch"),
            ({"exclusion": "looked_wrong"}, "exclusion_not_registered"),
        ):
            with self.subTest(code=code):
                found = card(item, [*toy.runs(item)[:-1], toy.run(item, "federated", 7, **change)])
                self.assertEqual(found["finding"], "incomplete")
                self.assertIn(code, found["problems"])
                self.assertIn(("not_usable", code), events(found))
        found = card(item, [*toy.runs(item), toy.run(item, "federated", 99)])
        self.assertIn("seed_not_registered", found["problems"])

    def test_arms_trained_on_different_records(self) -> None:
        item = toy.registration()
        runs = toy.runs(item)
        runs[-1]["trained_cells"] = toy.TRAIN[1:]
        found = card(item, runs)
        self.assertEqual(found["finding"], "incomplete")
        self.assertIn("arms_trained_on_different_populations", found["problems"])

    def test_registered_exclusion(self) -> None:
        item = toy.registration()
        runs = toy.runs(item)
        runs[-1]["exclusion"] = "generator_fault"
        found = card(item, runs)
        self.assertEqual(found["pairs"], {"planned": 8, "complete": 7, "missing": 0, "excluded": 1})
        self.assertIn(("excluded", "generator_fault"), events(found))

    def test_impossible_runs(self) -> None:
        item = toy.registration()
        more = copy(toy.run(item, "local", 0)["clients"])
        more["accepted"] = 4
        for change, code in (
            ({"clients": more}, "client_counts_mismatch"),
            ({"failure": "hidden"}, "failure_mismatch"),
            ({"finished_at": "2029-01-01T00:00:00Z"}, "invalid_interval"),
            ({"arm": "third"}, "unknown_arm"),
        ):
            self.refused(code, card, item, [toy.run(item, "local", 0) | change])
        self.refused("duplicate_attempt", card, item, [toy.run(item, "local", 0)] * 2)
        for run in (None, {}, {**toy.run(item, "local", 0), "seed": "0"}):
            self.refused("schema_violation", card, item, [toy.run(item, "local", 1), run])


class History(ContractTest):
    def test_an_endpoint_changed_after_results_is_exploratory(self) -> None:
        old = toy.registration()
        new = toy.registration(supersedes=payload_digest(old))
        new["endpoints"][0]["primary"], new["endpoints"][1]["primary"] = False, True
        self.assertEqual(amendments(old, new), ["endpoints"])
        found = card(new, replaced=(old, toy.runs(old)))
        self.assertEqual(found["standing"], "exploratory")
        self.assertIn("endpoints_changed_after_results", found["problems"])
        claim = Claims().claim(new, found, endpoint="accuracy")
        self.assertEqual(claim, ["exploratory_only"])
        # Before any run an amendment is an ordinary correction.
        self.assertEqual(card(new, replaced=(old, []))["standing"], "confirmatory")
        # Saying nothing about the earlier runs does not help.
        found = card(new)
        self.assertEqual(found["standing"], "exploratory")
        self.assertIn("replaced_registration_not_supplied", found["problems"])
        self.refused("supersedes_mismatch", card, old, replaced=None, successor=toy.registration())

    def test_withdrawn_and_superseded(self) -> None:
        item = toy.registration()
        runs = toy.runs(item)

        def withdrawal(kind, subject, at="2030-01-02T00:00:00Z"):  # type: ignore[no-untyped-def]
            return {"schema_version": "1.0.0", "subject": payload_digest(subject), "kind": kind, "reason": "generator_bug", "at": at}

        found = card(item, runs, withdrawals=[withdrawal("run", runs[-1])])
        self.assertEqual(found["finding"], "incomplete")
        self.assertIn(("withdrawn", "generator_bug"), events(found))
        found = card(item, runs, withdrawals=[withdrawal("registration", item)])
        self.assertEqual((found["status"], found["finding"]), ("withdrawn", "none"))
        self.assertEqual(card(item, runs, withdrawals=[withdrawal("run", runs[-1], "2030-03-01T00:00:00Z")])["finding"], "supported")
        found = card(item, runs, successor=toy.registration(supersedes=payload_digest(item)))
        self.assertEqual((found["status"], found["finding"], len(found["runs"])), ("superseded", "none", 16))


class Links(ContractTest):
    def test_privacy_needs_the_exact_consistent_assessment(self) -> None:
        good = assess(toy_privacy.case())
        self.assertEqual(good["status"], "consistent")
        item = toy.registration(privacy={"claim": good["claim"], "assessment": payload_digest(good)})
        self.assertEqual(card(item, assessment=good)["privacy"], "consistent_on_paper")
        refused = {**good, "status": "refused"}
        for assessment in (None, refused):
            found = card(item, assessment=assessment)
            self.assertEqual(found["privacy"], "unsupported")
            self.assertIn("privacy_claim_unsupported", found["problems"])
        self.assertEqual(card()["privacy"], "no_claim")

    def test_reproduction_is_read_from_the_registered_protocol(self) -> None:
        protocol = toy_reproduction.protocol()
        item = toy.registration(reproduction=payload_digest(protocol))
        self.assertEqual(card(item)["reproduction"], "not_done")
        bad = toy_reproduction.runs(protocol, outputs=[{"name": "result", "digest": digest("b"), "values": None}])
        for runs, state in (
            (toy_reproduction.runs(protocol), "second_operator_agrees"), (bad, "second_operator_disagrees"),
            (toy_reproduction.runs(protocol)[:2], "not_done"),
        ):
            delta = compare(protocol, [toy_reproduction.manifest()], runs, at=NOW)
            self.assertEqual(card(item, delta=delta)["reproduction"], state)
        self.refused("reproduction_mismatch", card, toy.registration(reproduction=digest("0")), delta=delta)


class Claims(ContractTest):
    def claim(self, item, found, **changes):  # type: ignore[no-untyped-def]
        claim = {
            "schema_version": "1.0.0", "card": payload_digest(found), "text": "In the synthetic population it helped.",
            "endpoint": "error", "direction": "better", "sites": list(toy.SITES), "subgroups": [],
            "time": item["population"]["time"]["test"], "about": "this_synthetic_population", **changes,
        }
        return check_claim(claim, found, item)

    def test_scope(self) -> None:
        item = toy.registration()
        found = card(item)
        self.assertEqual(self.claim(item, found), ["membership_unassessed"])
        for changes, code in (
            ({"sites": [*toy.SITES, "site-d"]}, "extrapolates_to_other_sites"),
            ({"sites": ["site-a"]}, "site_not_tested_alone"),
            ({"subgroups": ["group-1"]}, "subgroup_not_tested_alone"),
            ({"time": {"from": "2029-07-01T00:00:00Z", "until": "2031-01-01T00:00:00Z"}}, "extrapolates_in_time"),
            ({"about": "real_population"}, "synthetic_evidence_only"),
            ({"about": "clinical_benefit"}, "synthetic_evidence_only"),
            ({"about": "institutional_adoption"}, "synthetic_evidence_only"),
            ({"about": "privacy"}, "synthetic_evidence_only"),
            ({"endpoint": "accuracy"}, "endpoint_not_primary"),
            ({"direction": "no_difference_shown"}, "finding_does_not_say_so"),
        ):
            self.assertEqual(self.claim(item, found, **changes), [code])
        self.assertIn("extrapolates_to_other_subgroups", self.claim(item, found, subgroups=["group-3"]))
        self.refused("reference_mismatch", self.claim, item, found, card=digest("0"))

    def test_the_finding_limits_the_sentence(self) -> None:
        item = toy.registration()
        null = card(item, toy.runs(item, 1))
        self.assertEqual(self.claim(item, null), ["finding_does_not_say_so"])
        self.assertEqual(self.claim(item, null, direction="no_difference_shown"), [])
        hurt = card(item, toy.runs(item, 20, group_2=-20))
        self.assertEqual(self.claim(item, hurt), ["subgroup_loss_not_mentioned"])
        even = card(item, toy.runs(item, 1, group_2=-20))
        self.assertEqual(self.claim(item, even, direction="no_difference_shown"), ["subgroup_loss_not_mentioned"])
        item["hypothesis"].update(kind="not_worse", margin=5)
        self.assertEqual(self.claim(item, card(item)), ["stronger_than_registered"])


class Sealing(ContractTest):
    def test_every_card_is_no_decision(self) -> None:
        def record(kind, name, payload):  # type: ignore[no-untyped-def]
            return seal(
                kind=f"experiment.{kind}", subject_id=f"synthetic:experiment:{name}", payload=payload,
                purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
            )

        item = toy.registration()
        registration = record("registration", "one", item)
        for gain in (20, 1, -20):
            runs = [record("run", f"{r['arm']}-{r['seed']}", r) for r in toy.runs(item, gain)]
            sealed = seal_card(registration, runs, actor=ACTOR, created_at=NOW)
            verify(sealed)
            self.assertEqual(sealed["envelope"]["decision"]["outcome"], "NO_DECISION")
            self.assertIn("review_not_obtained", sealed["envelope"]["decision"]["reasons"])
        altered = copy(runs[0])
        altered["payload"]["results"][0]["value"] += 1
        self.refused("digest_mismatch", seal_card, registration, [altered], actor=ACTOR, created_at=NOW)
        self.refused("wrong_kind", seal_card, runs[0], runs, actor=ACTOR, created_at=NOW)


if __name__ == "__main__":
    unittest.main()
