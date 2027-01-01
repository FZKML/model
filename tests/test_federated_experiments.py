"""Matched synthetic comparisons keep the workload, losses, and failure ledger visible."""

from experiments import analyse, problems
from experiments.federated import (CONTRASTS, EXPECTED, MODES, ROUNDS, SCENARIOS, SEEDS, STEPS, TRAIN,
                                  _fit, _run, _weighted_mean, execute, identities, registration, regression_report, report)
from fzkml_common import canonical, loads, payload_digest
from support import ContractTest


class Federation(ContractTest):
    def test_exact_weighted_reference_and_fixed_point_ties(self):
        # (1 + 3*5)/4 = 4 and (-2 + 3*4)/4 = 5/2, rounded to the even integer.
        self.assertEqual(_weighted_mean([(1, -2), (5, 4)], [1, 3]), (4, 2))
        self.assertEqual(_weighted_mean([(-1, 2), (-5, -4)], [1, 3]), (-4, -2))
        self.refused("invalid_update_weights", _weighted_mean, [(1, 1)], [0])
        self.refused("invalid_update_weights", _weighted_mean, [(1, 1)], [1, 2])
        # With one (x=1, y=0, label=1) row, two grid steps contribute 4 each.
        self.assertEqual(_fit((0, 0), [(1, 0, 1)]), (8, 0))

    def test_update_batches_commit_round_and_mode(self):
        avg = execute("partial_participation", 0, "fedavg")
        prox = execute("partial_participation", 0, "fedprox")
        self.assertEqual(avg, execute("partial_participation", 0, "fedavg"))
        committed = [identity for identity, (active, _, _) in zip(avg["update_batches"], avg["participation"], strict=True)
                     if active]
        self.assertTrue(committed)
        self.assertEqual(len(set(committed)), len(committed))
        self.assertTrue(all(identity and identity.startswith("sha256:") for identity in committed))
        self.assertTrue(set(committed).isdisjoint(prox["update_batches"]))
        self.assertEqual(execute("no_participation", 0, "fedavg")["update_batches"], [None] * ROUNDS)

    def test_fixed_attendance_and_work_budgets_are_matched(self):
        for name in SCENARIOS:
            for seed in SEEDS:
                sample = [execute(name, seed, mode) for mode in MODES]
                self.assertEqual(len({tuple(result["participation"]) for result in sample}), 1)
                self.assertEqual(len({tuple(result["trained_sites"]) for result in sample}), 1)
                self.assertEqual(len({result["examples"] for result in sample}), 1)
                for result in sample:
                    self.assertEqual(len(result["history"]), ROUNDS)
                    self.assertEqual(result["examples"], result["completed"] * TRAIN * 2 * STEPS)
                self.assertEqual(sample[1]["bytes"], 0)
                self.assertEqual(sample[2]["bytes"], 32 * sample[2]["completed"])
                self.assertEqual(sample[3]["bytes"], sample[2]["bytes"])
                self.assertEqual(sample[0]["bytes"], len(sample[0]["trained_sites"]) * TRAIN * 2 * 24)
        partial = [execute("partial_participation", seed, "fedavg") for seed in SEEDS]
        self.assertTrue(any(late > 0 for result in partial for _, _, late in result["participation"]))
        self.assertTrue(any(drop > 0 for result in partial for _, drop, _ in result["participation"]))

    def test_metrics_and_membership_are_registered_in_each_paired_card(self):
        value = report("heterogeneous")
        self.assertEqual(tuple(tuple(row["arms"]) for row in value["comparisons"]), CONTRASTS)
        self.assertEqual(value["independent_acceptance"], "NOT_OBTAINED")
        for pair in value["comparisons"]:
            item, card = pair["registration"], pair["card"]
            self.assertEqual((card["registration"], card["membership"]["status"]), (payload_digest(item), "DISJOINT"))
            self.assertEqual(card["pairs"]["complete"], len(SEEDS))
            self.assertEqual({row["scope"]["kind"] for row in card["estimates"]}, {"all", "site", "subgroup"})
            self.assertEqual(card["privacy"], "no_claim")
            self.assertEqual(card["learning_validity_review"], "NOT_OBTAINED")
        found = [row["card"]["finding"] for row in value["comparisons"]]
        self.assertIn("worse", found)
        self.assertIn("not_shown", found)
        self.assertNotIn(b'local_identity', canonical(value))

    def test_contamination_gate_still_precedes_interpretation(self):
        from dataclasses import replace
        from experiments.overlap import Alias, alias_digest
        name, pair = "heterogeneous", ("centralized", "local_only")
        item, membership = registration(name, pair, identities(name))
        shared = membership.aliases[0].person
        target = membership.cells[-1].members[0].local_identity
        links = tuple(Alias(link.site, link.local_identity, shared) if link.local_identity == target else link
                      for link in membership.aliases)
        membership = replace(membership, aliases=links)
        item["membership"]["alias_map"] = alias_digest(links)
        self.assertIn("shared_member", problems(item, membership=membership, at="2030-02-01T00:00:00Z"))
        runs = [_run(item, mode, seed, execute(name, seed, mode)) for mode in pair for seed in SEEDS]
        found = analyse(item, runs, membership=membership, at="2030-02-01T00:00:00Z")
        self.assertEqual((found["membership"]["status"], found["finding"]), ("OVERLAP", "none"))

    def test_reproducible_reports_keep_all_failed_pairs(self):
        value = report("no_participation")
        for pair in value["comparisons"]:
            self.assertEqual(pair["card"]["finding"], "not_estimable")
            self.assertEqual(pair["card"]["pairs"]["complete"], 0)
            self.assertEqual(sum(row["event"] == "failed" for row in pair["card"]["ledger"]), len(SEEDS)*2)
        self.assertEqual(regression_report(), loads(EXPECTED.read_bytes()))
