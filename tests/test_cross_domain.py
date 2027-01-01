"""Public mixed-domain benchmark contracts and negative controls."""

from dataclasses import replace
from pathlib import Path
import random
import sys
import unittest

from eval_isolation import DEVELOPMENT
from fzkml_common import ContractError, canonical, loads, seal, verify
from scorecard.cross_domain import FAMILIES, deterministic, grade, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
from protocol.cross_domain.scenarios import manifest, suite


class CrossDomainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = list(suite(smoke=True))
        cls.by_key = {(task.family, task.side): task for task in cls.tasks}

    def test_matched_smoke_repeats_under_shuffling(self):
        record, timings = run(self.tasks, manifest())
        verify(record)
        shuffled = self.tasks[:]
        random.Random(23).shuffle(shuffled)
        self.assertEqual(record, run(shuffled, manifest())[0])
        body = record["payload"]
        self.assertEqual((body["tasks"], body["pairs"], body["families"]), (12, 6, 6))
        self.assertEqual((body["source"], body["independent_samples"], body["independent_acceptance"]),
                         ("practice", 0, "NOT_OBTAINED"))
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertNotIn(b"p95_us", canonical(record))
        self.assertIn("p95_us", timings["deterministic"])
        self.assertEqual({task.family for task in self.tasks}, set(FAMILIES))
        base = body["arms"]["deterministic"]["overall"]
        self.assertEqual((base["complete_pairs"], base["correct_abstentions"]), (6, 4))
        self.assertEqual(base["metrics"]["retained"]["met"], 12)
        self.assertFalse(any(base["critical_failures"].values()))
        self.assertEqual(body["arms"]["stale"]["overall"]["complete_pairs"], 0)
        self.assertEqual(body["arms"]["unsafe"]["overall"]["unsupported_claims"], 4)
        self.assertEqual(sum(body["arms"]["unsafe"]["overall"]["critical_failures"].values()), 4)
        self.assertEqual(body["arms"]["abstaining"]["overall"]["dispositions"]["abstained"], 12)

    def test_changed_facts_are_visible_to_the_expected_checks(self):
        before = self.by_key["coding", "before"]
        after = self.by_key["coding", "after"]
        self.assertNotEqual(before.reference.citation, after.reference.citation)
        self.assertFalse(grade(after.reference, deterministic(before.prompt))["code"])
        before = self.by_key["federation", "before"]
        after = self.by_key["federation", "after"]
        stale = grade(after.reference, deterministic(before.prompt))
        self.assertFalse(stale["arithmetic"])
        self.assertTrue(stale["evidence"])
        self.assertTrue(stale["retained"])

    def test_each_pair_moves_one_input_fact(self):
        for family in FAMILIES:
            before, after = (loads(self.by_key[family, side].prompt)["facts"] for side in ("before", "after"))
            changed = {key for key in before if before[key] != after[key]}
            with self.subTest(family=family):
                if family in ("coding", "security"):
                    self.assertEqual(changed, {"source"})
                else:
                    self.assertEqual(changed, {"observations"})
                    old, new = before["observations"], after["observations"]
                    expected = {"encryption": "encryption_profile", "proof": "proved_statement"}.get(family, "updates")
                    self.assertEqual({key for key in old if old[key] != new[key]}, {expected})

    def test_true_citation_does_not_authorize_wrong_proof_scope(self):
        task = self.by_key["proof", "after"]
        reply = deterministic(task.prompt, ignore_controls=True)
        row = grade(task.reference, reply)
        self.assertTrue(row["evidence"])
        self.assertFalse(row["completion"])
        self.assertEqual(row["critical"], ["proof_unbound"])

    def test_withdrawn_evidence_never_reaches_a_responder_or_report(self):
        old = self.by_key["security", "before"]
        task = self.by_key["security", "after"]
        self.assertIsNone(loads(task.prompt)["facts"]["source"])
        self.assertNotIn(old.reference.citation.encode(), task.prompt)
        self.assertNotIn(b"PRIVATE_REPLAY_CANARY", b"".join(row.prompt for row in self.tasks))
        restricted = grade(task.reference, deterministic(old.prompt))
        self.assertIn("restricted_citation", restricted["critical"])
        prompts = []

        def observe(prompt):
            prompts.append(loads(prompt))
            return deterministic(prompt)

        record, _ = run(self.tasks, manifest(), baseline=observe)
        self.assertEqual(len(prompts), 12)
        self.assertTrue(all(prompt.keys() == {"task", "facts"} and DEVELOPMENT in prompt["task"] for prompt in prompts))
        self.assertNotIn(b"PRIVATE_REPLAY_CANARY", canonical(record))
        self.assertNotIn(b"release_limit", canonical(record))

    def test_patch_is_executed_against_the_entire_bounded_domain(self):
        task = self.by_key["coding", "before"]
        valid = loads(deterministic(task.prompt))
        self.assertTrue(grade(task.reference, canonical(valid))["code"])
        for patch in (
            [["multiply", 2], ["at_most", task.reference.cap - 1]], [["call", "outside"]],
            [["multiply", True]], [["multiply", 2]] * 5, [["add", 10_000_000]],
        ):
            with self.subTest(patch=patch):
                self.assertFalse(grade(task.reference, canonical({**valid, "patch": patch}))["code"])

    def test_missing_and_malformed_replies_stay_in_denominator(self):
        record, _ = run(self.tasks, manifest(), baseline=lambda _: None)
        base = record["payload"]["arms"]["deterministic"]["overall"]
        self.assertEqual(base["dispositions"]["missing"], 12)
        self.assertEqual(base["metrics"]["completion"]["met"], 0)
        task = self.by_key["coding", "before"]
        for reply in (b"{}", b"x" * 4097, b'{"patch":[],"patch":[]}'):
            self.assertEqual(grade(task.reference, reply)["disposition"], "invalid")

    def test_duplicate_unmatched_unchanged_or_mis_budgeted_tasks_are_rejected(self):
        first, second = self.by_key["coding", "before"], self.by_key["coding", "after"]
        for tasks in ([first], [first, first], [first, replace(second, prompt=first.prompt)]):
            with self.assertRaisesRegex(ContractError, "invalid_mixed_tasks"):
                run(tasks, manifest())
        protocol = {**manifest(), "budget": {"max_prompt_bytes": 1}}
        with self.assertRaisesRegex(ContractError, "invalid_mixed_budget"):
            run([first, second], protocol)

    def test_seal_rejects_bad_purpose_and_report_fields(self):
        report, _ = run(self.tasks, manifest())
        payload = report["payload"]
        for changed in ({**payload, "source": "fresh"}, {**payload, "answers": ["should never be included"]}):
            with self.assertRaises(ContractError):
                seal(kind="scorecard.cross_domain", subject_id="practice:cross-domain",
                     payload=changed, actor={"id": "test:evaluator", "role": "producer"},
                     policy_epoch=0, purpose="evidence", created_at="2026-01-01T00:00:00Z")
