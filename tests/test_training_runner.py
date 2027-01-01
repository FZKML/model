"""Scripted training stays deterministic, scoped to train, and incapable of activation."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
import sys
import unittest

from fzkml_common import ContractError, canonical, load, verify
from specialization_plan.training import Runner, ScriptedTrainer, federated_round, run_record
from specialization_plan.training.manifest import _roster, digest, pin, schedule
from support import reseal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docs" / "specialization"))
from rehearse_training import NOW, materials, rehearse

_cached = lru_cache(maxsize=3)(materials)


class TrainingRunnerTest(unittest.TestCase):
    def setUp(self):
        self.settings, self.manifest, self.script, self.state = deepcopy(_cached("lora", "phased"))
        self.guard = lambda: self.state

    def runner(self, **kw):
        return Runner(self.manifest, self.settings["inputs"], self.script, self.guard, **kw)

    def test_exact_restart_and_frozen_baseline_without_held_data(self):
        run = self.runner()
        run.step(expected_head=None)
        head = run.head
        with self.assertRaisesRegex(ContractError, "^training_interrupted$"):
            run.step(expected_head=head, interrupt_before_commit=True)
        self.assertEqual(run.head, head)
        restored = self.runner(checkpoints=[load(canonical(record)) for record in run.checkpoints], expected_head=head)
        for _ in range(7):
            run.step(expected_head=run.head)
            restored.step(expected_head=restored.head)
        self.assertEqual(run.checkpoints, restored.checkpoints)
        closed = run.report()
        verify(closed)
        body = closed["payload"]
        self.assertEqual((body["status"], body["committed_steps"], body["route"]), ("complete", 8, "frozen_baseline"))
        self.assertEqual((body["authority"], body["independent_acceptance"], body["usage"]["tokens"]),
                         ("NONE", "NOT_OBTAINED", 256))
        with self.assertRaisesRegex(ContractError, "^training_complete$"):
            run.step(expected_head=run.head)
        inputs = self.settings["inputs"]
        roster, _ = _roster(inputs)
        order = schedule(roster, self.settings["phases"], self.settings["seed"], self.settings["config"]["batch_size"])
        planned = {name for batch in order for name in batch}
        self.assertLessEqual(planned, set(inputs.split["train"]))
        self.assertFalse(planned & set(inputs.split["test"] + inputs.split["validation"]))
        self.assertNotIn(b"held-out", canonical(closed))
        self.assertNotIn(b"synthetic:item-", canonical(closed))

    def test_supervised_and_quantized_manifest_use_the_same_checkpoint(self):
        identities = []
        for method in ("sft", "qlora"):
            with self.subTest(method=method):
                settings, manifest, script, source = _cached(method, "phased")
                run = Runner(manifest, settings["inputs"], script, lambda: source)
                checkpoint = run.step(expected_head=None)
                verify(checkpoint)
                self.assertEqual(manifest["payload"]["candidate"]["method"], method)
                identities.append(tuple(manifest["payload"][field] for field in ("base", "tokenizer", "template")))
        self.assertEqual(*identities)

    def test_phase_weights_preserve_a_general_case_and_change_coverage(self):
        first, second = (rehearse("lora", mode) for mode in ("uniform", "phased"))
        self.assertNotEqual(first["sampling_by_task"], second["sampling_by_task"])
        for row in (first, second):
            self.assertGreaterEqual(row["sampling_by_task"]["evidence_grounded_engineering"], 2)
            self.assertEqual(row["withdrawn"]["payload"]["status"], "stopped")
            self.assertEqual(row["withdrawn"]["payload"]["reasons"], ["training_source_withdrawn"])

    def test_live_rights_and_identity_refusals_do_not_commit_anything(self):
        run = self.runner()
        first = run.step(expected_head=None)
        head = run.head
        _, rights = _roster(self.settings["inputs"])
        initial = self.state
        cases = (
            ("stopped", "training_stopped", {"stopped": True}),
            ("policy", "training_policy_changed", {"epoch": 1}),
            ("late", "training_outside_window", {"at": "2032-01-01T00:00:00Z"}),
            ("too early", "training_outside_window", {"at": "2029-01-01T00:00:00Z"}),
            ("dataset", "training_dataset_changed", {"dataset": pin("replacement dataset")}),
            ("base", "training_model_changed", {"base": pin("other base")}),
            ("tokenizer", "training_model_changed", {"tokenizer": pin("other tokenizer")}),
            ("template", "training_model_changed", {"template": pin("other template")}),
            ("runtime", "training_model_changed", {"runtime": pin("other runtime")}),
            ("permission absent", "training_rights_unavailable", {"rights": frozenset()}),
            ("permission revoked", "training_rights_unavailable", {"revoked": frozenset({rights[0]["decision"]})}),
            ("source withdrawn", "training_source_withdrawn", {"revoked": frozenset({rights[0]["source"]})}),
            ("derivative withdrawn", "training_source_withdrawn", {"revoked": frozenset({rights[0]["content"]})}),
            ("artifact withdrawn", "training_source_withdrawn", {"revoked": frozenset({rights[0]["artifact"]})}),
            ("protocol revoked", "training_evidence_revoked", {"revoked": frozenset({self.manifest["payload"]["protocol"]})}),
            ("checkpoint revoked", "training_checkpoint_revoked", {"revoked": frozenset({head})}),
        )
        for name, code, changes in cases:
            with self.subTest(name=name):
                self.state = replace(initial, **changes)
                with self.assertRaisesRegex(ContractError, f"^{code}$"):
                    run.step(expected_head=head)
                self.assertEqual(run.checkpoints, (first,))
                self.assertEqual(run.report()["payload"]["reasons"], [code])
        self.state = replace(initial, revoked=frozenset({rights[0]["source"]}))
        with self.assertRaisesRegex(ContractError, "^training_source_withdrawn$"):
            self.runner(checkpoints=[first], expected_head=head)

    def test_withdrawal_between_work_and_commit_discards_the_attempt(self):
        _, rights = _roster(self.settings["inputs"])
        withdrawn = replace(self.state, revoked=frozenset({rights[0]["source"]}))
        samples = iter([self.state, self.state, withdrawn])
        runner = Runner(self.manifest, self.settings["inputs"], self.script, lambda: next(samples))
        with self.assertRaisesRegex(ContractError, "^training_source_withdrawn$"):
            runner.step(expected_head=None)
        self.assertIsNone(runner.head)

    def test_two_writers_with_the_same_head_cannot_append_twice(self):
        run = self.runner()

        def advance(_):
            try:
                run.step(expected_head=None)
            except ContractError as error:
                return error.code
            return "committed"

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(advance, (1, 2)), ["committed", "training_checkpoint_head_changed"])
        self.assertEqual(len(run.checkpoints), 1)

    def test_replay_rejects_resealed_or_missing_checkpoint_state(self):
        run = self.runner()
        first = run.step(expected_head=None)
        second = run.step(expected_head=run.head)
        for name, edit in (
            ("optimizer_state", pin("modified optimizer")), ("rng_state", pin("changed RNG")),
            ("model_state", pin("changed parameter state")), ("batch", pin("wrong batch")),
            ("previous", pin("wrong parent")), ("step", 8), ("usage", {"tokens": 1, "device_seconds": 0,
                                                                     "storage_bytes": 0, "memory_bytes": 0, "cost_micros": 0}),
        ):
            with self.subTest(name=name):
                forged = deepcopy(second)
                forged["payload"][name] = edit
                forged = reseal(forged)
                with self.assertRaisesRegex(ContractError, "^training_checkpoint_chain$"):
                    self.runner(checkpoints=[first, forged], expected_head=digest(forged))
        for bad in ([second], [second, first], [first, first]):
            with self.subTest(len_=len(bad)), self.assertRaisesRegex(ContractError, "^training_checkpoint_chain$"):
                self.runner(checkpoints=bad, expected_head=digest(bad[-1]))
        with self.assertRaisesRegex(ContractError, "^training_checkpoint_head_changed$"):
            self.runner(checkpoints=[first], expected_head=digest(second))

    def test_configuration_scope_cannot_widen(self):
        cases = (
            ("unknown candidate", "training_method_unavailable", lambda settings: settings.update(candidate="outside")),
            ("composition is not a training method", "training_method_unavailable", lambda settings: settings.update(candidate="composition")),
            ("seed", "training_unplanned_seed", lambda settings: settings.update(seed=999)),
            ("optimizer rate", "training_configuration_mismatch",
             lambda settings: settings["config"]["optimizer"].update(learning_rate_ppm=20_000)),
            ("token budget", "training_budget_exceeded", lambda settings: settings["budget"].update(tokens=2000)),
            ("memory", "training_budget_exceeded", lambda settings: settings["budget"].update(memory_bytes=2048)),
            ("compute", "training_budget_exceeded", lambda settings: settings["budget"].update(device_seconds=60)),
            ("storage", "training_budget_exceeded", lambda settings: settings["budget"].update(storage_bytes=2048)),
            ("phase steps", "training_budget_exceeded", lambda settings: settings["phases"][0].update(steps=5)),
            ("missing general task", "training_curriculum_coverage", lambda settings: settings["phases"][0]["weights"].pop(
                next(i for i, row in enumerate(settings["phases"][0]["weights"]) if row["task"] == "evidence_grounded_engineering"))),
            ("framework execution", "schema_violation", lambda settings: settings["toolchain"].update(backend="transformers")),
            ("real authorization", "schema_violation", lambda settings: settings["toolchain"].update(dependency_approval="approved")),
        )
        for name, code, edit in cases:
            with self.subTest(name=name):
                settings = deepcopy(self.settings)
                edit(settings)
                with self.assertRaisesRegex(ContractError, f"^{code}"):
                    run_record(**settings)

    def test_backend_and_script_cannot_be_substituted(self):
        class HostTrainer(ScriptedTrainer):
            pass

        for trainer, reason in ((HostTrainer(self.script.charges), "training_live_backend_refused"),
                                (ScriptedTrainer([{}] * 8), "training_script_mismatch")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ContractError, f"^{reason}$"):
                Runner(self.manifest, self.settings["inputs"], trainer, self.guard)

    def test_budget_exhaustion_preserves_committed_cost_and_cursor(self):
        settings = deepcopy(self.settings)
        settings["budget"]["tokens"] = 64
        record = run_record(**settings)
        runner = Runner(record, settings["inputs"], self.script, self.guard)
        for _ in range(2):
            runner.step(expected_head=runner.head)
        prefix = runner.checkpoints
        with self.assertRaisesRegex(ContractError, "^training_budget_exceeded$"):
            runner.step(expected_head=runner.head)
        self.assertEqual(runner.checkpoints, prefix)
        observed = runner.report()["payload"]
        self.assertEqual(observed["usage"]["tokens"], 64)
        self.assertEqual((observed["status"], observed["reasons"]), ("failed", ["training_budget_exceeded"]))


class FederatedTrainingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings, cls.manifest, cls.script, cls.live = materials("lora", "phased", federated=True)

    def round_args(self):
        policy = self.manifest["payload"]["federated"]
        value = pin([[[3, 5], [2, 1]]])
        return {"run": self.manifest, "step": 1, "base": self.manifest["payload"]["base"], "seed": 2,
                "target": policy["target"], "oracle_target": policy["oracle_target"], "oracle": policy["oracle"],
                "split": self.manifest["payload"]["split"], "dense": value, "stacked": value, "at": NOW,
                "updates": [{"site": entry["site"], "rank": entry["rank_cap"], "train": entry["train"],
                             "holdout": entry["holdout"], "weight": 2, "alpha": 4} for entry in policy["sites"]]}

    def runner(self, **args):
        return Runner(self.manifest, self.settings["inputs"], self.script, lambda: self.live, **args)

    def test_round_evidence_is_required_and_replayed_by_exact_digest(self):
        args = self.round_args()
        original = federated_round(**args)
        args["updates"].reverse()
        self.assertEqual(original, federated_round(**args))
        run = self.runner()
        with self.assertRaisesRegex(ContractError, "^training_round_required$"):
            run.step(expected_head=None)
        receipt = run.step(expected_head=None, round_record=original)
        with self.assertRaisesRegex(ContractError, "^training_round_missing$"):
            self.runner(checkpoints=[receipt], expected_head=digest(receipt))
        resume = self.runner(checkpoints=[receipt], expected_head=digest(receipt), rounds={digest(original): original})
        self.assertEqual(resume.head, digest(receipt))
        with self.assertRaisesRegex(ContractError, "^training_round_mismatch$"):
            resume.step(expected_head=resume.head, round_record=original)

    def test_rejects_wrong_lineage_site_rank_and_naive_aggregation(self):
        for key, value, reason in (
            ("base", pin("wrong base"), "training_round_mismatch"),
            ("target", "other_target", "training_round_mismatch"),
            ("oracle_target", "other.weight", "training_round_mismatch"),
            ("oracle", pin("wrong oracle"), "training_round_mismatch"),
            ("split", pin("wrong population"), "training_round_mismatch"),
            ("seed", 3, "training_round_mismatch"),
            ("stacked", pin("unequal naive factors"), "training_round_parity"),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(ContractError, f"^{reason}$"):
                federated_round(**{**self.round_args(), key: value})
        for key, value, reason in (("site", "unknown", "training_round_sites"),
                                   ("rank", 8, "training_round_rank"),
                                   ("holdout", pin("other holdout"), "training_round_membership")):
            args = self.round_args()
            args["updates"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ContractError, f"^{reason}$"):
                federated_round(**args)

    def test_consumes_the_merged_s11_exact_represented_update(self):
        from fractions import Fraction

        from federated_adapter_support import evaluate, seeded

        plan, updates = seeded(2)
        plan = replace(plan, index=1)
        updates = tuple(replace(update, round=1) for update in updates)
        result = evaluate(plan, updates)
        self.assertEqual(plan.base, self.manifest["payload"]["base"])
        self.assertEqual(plan.target, self.manifest["payload"]["federated"]["oracle_target"])
        self.assertEqual(result["dense"], result["stacked"])

        def represented(matrix):
            return pin([[[value.numerator, value.denominator] for value in map(Fraction, row)] for row in matrix])

        args = self.round_args()
        sites = {row["site"]: row for row in args["updates"]}
        args["updates"] = [
            {**sites[update.site], "rank": update.rank, "weight": update.weight, "alpha": update.alpha}
            for update in updates
        ]
        row = federated_round(**{**args, "dense": represented(result["dense"]), "stacked": represented(result["stacked"])})
        self.assertEqual(self.runner().step(expected_head=None, round_record=row)["payload"]["federated_round"], digest(row))
