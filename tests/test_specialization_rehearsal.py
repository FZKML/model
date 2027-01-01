"""Synthetic dataset, evaluation and adapter lifecycle acceptance for #171."""

from collections.abc import Mapping
from copy import deepcopy

from fzkml_common import canonical, sha256, verify
from specialization_support import digest
from support import ContractTest
from test_specialization_lifecycle import adapter, event, history, many, plan, split as legacy_split

from specialization_plan import Lifecycle, assignment_digest
from specialization_plan.dataset import STRATEGY, check_example, compile_dataset, dataset_record
from specialization_plan.protocol import compare, protocol_record
from specialization_plan.rehearsal import CUTOFF, EARLY, NOW, UNTIL, invented_items, observations, rehearse, rehearsal_inputs
from specialization_plan.split import sketch


class Dataset(ContractTest):
    def setUp(self):
        self.items, self.profiles, self.examples = invented_items()

    def seal(self, **changes):
        opts = {"profiles": self.profiles, "examples": self.examples, "preprocessing_code": digest("generator"),
                "preprocessing_config": digest("config"), "at": EARLY, "policy_epoch": 1, **changes}
        return dataset_record("synthetic:dataset", self.items, **opts)

    def compile(self, record, **changes):
        current = record["envelope"]["digest"]
        opts = {"expected_dataset": current, "current_dataset": current, "cutoff": CUTOFF, "now": NOW,
                "until": UNTIL, "seed": 495, **changes}
        return compile_dataset(record, self.items, **opts)

    def test_exact_record_replays_without_payload(self):
        record = self.seal()
        self.items.reverse()
        self.assertEqual(self.seal(), record)
        self.assertEqual(verify(record), record)
        self.assertNotIn(b'"context"', canonical(record))
        self.assertNotIn(b'"answer"', canonical(record))
        self.assertNotIn(b'"sketch"', canonical(record))
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual({one["task"] for one in record["payload"]["profiles"]}, set(STRATEGY))

    def test_family_assignments_are_disjoint_and_replayable(self):
        sealed = self.seal()
        split = self.compile(sealed)
        self.items.reverse()
        self.assertEqual(self.compile(sealed), split)
        family = {one["item"]: one["family"] for one in split["families"]}
        parts = [{family[name] for name in split[part]} for part in ("train", "validation", "test")]
        self.assertTrue(all(parts))
        self.assertEqual(sum(map(len, parts)), len(set.union(*parts)))
        self.assertTrue(all(len(split[part]) % 3 == 0 for part in ("train", "validation", "test")))
        state = Lifecycle.replay([event("items", self.items), event("split", split)])
        self.assertEqual(len(state.standing()["splits"]), 1)

    def test_public_benchmark_excludes_whole_family_for_exact_and_near_duplicate_matches(self):
        record = self.seal()
        group = {one["id"] for one in self.items[:3]}
        exact = self.compile(record, exposed_digests=[self.items[0]["content_sha256"]])
        marks = self.items[0]["sketch"][:-1]
        near = self.compile(record, exposed=[marks])
        for changed in (exact, near):
            self.assertTrue(group <= {row["id"] for row in changed["excluded"] if "exposed_task" in row["reasons"]})
            self.assertTrue(group.isdisjoint(set(changed["train"] + changed["validation"] + changed["test"])))
        self.assertNotEqual(exact["exposure_snapshot"], near["exposure_snapshot"])

    def test_source_alias_or_family_straddling_cutoff_is_excluded(self):
        early, late = self.items[0]["id"], self.items[15]["id"]
        for field in ("family", "source_artifact"):
            with self.subTest(field=field):
                profiles = deepcopy(self.profiles)
                profiles[late][field] = profiles[early][field]
                split = self.compile(self.seal(profiles=profiles))
                exclusions = {row["id"]: row["reasons"] for row in split["excluded"]}
                self.assertIn("spans_the_cutoff", exclusions[early])
                self.assertIn("spans_the_cutoff", exclusions[late])

    def test_bad_output_or_metadata_never_builds_a_dataset(self):
        sample = self.items[0]
        name = sample["id"]
        body = {**self.examples[name], "answer": False}
        sample["content_sha256"] = sha256(canonical(body))
        sample["sketch"] = sketch(canonical(body).decode())
        self.assertFalse(check_example(body)["passed"])
        self.refused("incorrect_generated_example", self.seal, examples={**self.examples, name: body})
        self.refused("example_digest_mismatch", self.seal)
        sample["content_sha256"] = sha256(canonical(self.examples[name]))
        self.refused("example_sketch_mismatch", self.seal)
        self.refused("invalid_synthetic_example", check_example, {**body, "synthetic": False})

    def test_rights_expiry_lineage_cycles_and_missing_ancestors_refuse(self):
        first, second = self.items[:2]
        original = deepcopy(first)
        for rights in (None, {**original["rights"], "expires_at": UNTIL}, {**original["rights"], "operation": "retrieval"}):
            first["rights"] = rights
            self.refused("training_rights_unavailable", self.compile, self.seal())
        first.update(original)
        first["derived_from"] = ["synthetic:missing"]
        self.refused("preprocessing_ancestor_unknown", self.compile, self.seal())
        first["derived_from"] = [second["id"]]
        second["derived_from"] = [first["id"]]
        self.refused("preprocessing_cycle", self.compile, self.seal())

    def test_changed_items_rights_or_withdrawal_invalidates_the_exact_snapshot(self):
        initial = self.seal()
        original = initial["envelope"]["digest"]
        source = self.items[0]["source"]
        withdrawal = {"source": source, "at": NOW, "decision": digest("owner:revoked")}
        current = self.seal(at=NOW, policy_epoch=2, previous=initial, withdrawals=[withdrawal])
        self.refused("dataset_snapshot_changed", self.compile, initial, current_dataset=current["envelope"]["digest"])
        self.refused("source_withdrawn", self.compile, current)
        self.refused("withdrawal_history_changed", self.seal, at=UNTIL, policy_epoch=2, previous=current)
        self.items[0]["revision"] = "2"
        self.refused("dataset_items_changed", self.compile, initial, current_dataset=original)

    def test_source_revision_cannot_refer_to_inconsistent_artifacts(self):
        self.items[1]["source"] = self.items[0]["source"]
        self.refused("source_identity_conflict", self.compile, self.seal())

    def test_withdrawn_ancestor_remains_blocked_after_source_and_item_are_renamed(self):
        first, derived = self.items[:2]
        derived["derived_from"] = [first["id"]]
        old = self.seal()
        withdrawal = {"source": first["source"], "at": NOW, "decision": digest("synthetic:withdrawn")}
        self.items.pop(0)
        del self.profiles[first["id"]], self.examples[first["id"]]
        renamed = "synthetic:renamed-copy"
        self.profiles[renamed] = self.profiles.pop(derived["id"])
        self.examples[renamed] = self.examples.pop(derived["id"])
        derived.update(id=renamed, source="synthetic:different-source", derived_from=[])
        new = self.seal(at=NOW, policy_epoch=2, previous=old, withdrawals=[withdrawal])
        self.assertIn(derived["content_sha256"], new["payload"]["withdrawn_inputs"]["content"])
        self.refused("source_withdrawn", self.compile, new)


class Protocol(ContractTest):
    @classmethod
    def setUpClass(cls):
        cls.items, cls.dataset, cls.split, cls.study, cls.design = rehearsal_inputs()
        cls.current = cls.dataset["envelope"]["digest"]
        cls.protocol = cls.seal_plan()

    @classmethod
    def seal_plan(cls, **changes):
        opts = {"dataset": cls.dataset, "current_dataset": cls.current, "items": cls.items, "split": cls.split,
                "study": cls.study, "design": cls.design, "at": NOW, **changes}
        return protocol_record("synthetic:protocol", **opts)

    def report(self, rows, **changes):
        opts = {"current_dataset": self.current, "at": NOW, **changes}
        result = compare(self.protocol, self.split, self.dataset, rows, **opts)
        self.assertEqual(result["payload"]["independent_acceptance"], "NOT_OBTAINED")
        return {one["candidate"]: one for one in result["payload"]["assessments"]}

    def test_all_methods_and_controls_are_exercised(self):
        report = self.report(observations(self.protocol, self.split, self.dataset))
        self.assertEqual(report["lora"]["finding"], "thresholds_met")
        self.assertEqual(report["qlora"]["finding"], "thresholds_met")
        self.assertEqual(report["composition"]["finding"], "thresholds_met")
        self.assertEqual(report["specialist"]["finding"], "thresholds_met")
        self.assertIn("possible_overfitting", report["sft"]["reasons"])
        self.assertIn("critical_gate_failed", report["continual"]["reasons"])
        self.assertEqual(report["lora"]["coverage"]["test"], 3 * len(self.split["test"]))

    def test_plan_refuses_invalid_method_and_inconsistent_serving_pins(self):
        update = deepcopy(self.design)
        next(one for one in update["candidates"] if one["method"] == "qlora")["quantization"] = None
        self.refused("schema_violation", self.seal_plan, design=update)
        update = deepcopy(self.design)
        update["pins"]["tokenizer"] = digest("other")
        self.refused("protocol_serving_mismatch", self.seal_plan, design=update)
        update = deepcopy(self.design)
        update["candidates"][0]["budget"]["memory_bytes"] *= 2
        self.refused("candidate_budget_exceeded", self.seal_plan, design=update)

    def test_repinning_a_changed_assignment_or_exposure_does_not_replace_recomputation(self):
        replaced = deepcopy(self.split)
        moved = replaced["test"].pop()
        replaced["train"].append(moved)
        self.refused("protocol_inputs_mismatch", self.seal_plan, split=replaced,
                     study={**self.study, "split_assignment": assignment_digest(replaced)})
        self.refused("protocol_inputs_mismatch", self.seal_plan, exposed_digests=[self.items[0]["content_sha256"]])

    def test_multiple_variants_and_seeds_do_not_inflate_family_count(self):
        stronger = deepcopy(self.design)
        stronger["thresholds"]["minimum_families_per_task"] = 2
        protocol = self.seal_plan(design=stronger)
        report = compare(protocol, self.split, self.dataset, observations(protocol, self.split, self.dataset),
                         current_dataset=self.current, at=NOW)
        lora = next(one for one in report["payload"]["assessments"] if one["candidate"] == "lora")
        self.assertIn("insufficient_cases", lora["reasons"])
        self.assertEqual(lora["finding"], "no_decision")

    def test_missing_failed_duplicate_unmatched_and_expired_observations(self):
        rows = list(observations(self.protocol, self.split, self.dataset))
        first, *rest = rows
        subset = [row for row in rows if row["arm"] in {"baseline", "retrieval", "tools", "lora"}]
        self.assertIn("missing_observation", self.report(rest)["lora"]["reasons"])
        self.assertIn("failed_observation", self.report([{**first, "status": "failed", "metrics": None}, *rest])["lora"]["reasons"])
        self.refused("observation_repeated", self.report, [*subset, subset[0]])
        self.refused("unexpected_observation", self.report, [{**first, "case": self.split["train"][0]}])
        self.refused("protocol_outside_window", self.report, [], at=UNTIL)
        self.refused("protocol_inputs_mismatch", self.report, [], current_dataset=digest("replacement"))

    def test_one_seed_and_one_family_can_fail_privacy_retention_and_resources(self):
        rows = list(observations(self.protocol, self.split, self.dataset))
        for row in rows:
            if row["arm"] == "lora" and row["seed"] == 2 and row["case"] in self.split["test"][:1]:
                row["metrics"].update(privacy=0, adversarial=0, citation=0, retention=0, throughput=1,
                                      peak_memory_bytes=2048, cost_per_verified_result_micros=1000)
        report = self.report(rows)
        self.assertEqual(report["lora"]["finding"], "thresholds_failed")
        self.assertEqual(set(report["lora"]["reasons"]), {"regression_privacy", "regression_adversarial", "regression_citation",
                         "regression_retention", "budget_peak_memory_bytes", "budget_cost_per_verified_result_micros"})

    def test_reordered_observations_are_exact_and_digest_bound(self):
        rows = list(observations(self.protocol, self.split, self.dataset))
        original = compare(self.protocol, self.split, self.dataset, rows, current_dataset=self.current, at=NOW)
        self.assertEqual(original, compare(self.protocol, self.split, self.dataset, reversed(rows), current_dataset=self.current, at=NOW))
        rows[0]["metrics"]["cost_per_verified_result_micros"] += 1
        revised = compare(self.protocol, self.split, self.dataset, rows, current_dataset=self.current, at=NOW)
        self.assertNotEqual(original["payload"]["observations"], revised["payload"]["observations"])


class Registry(ContractTest):
    def test_bad_event_shape_refuses_without_mutating_the_registry(self):
        state = Lifecycle.replay(history())
        snapshot = state.head, state.standing(), list(state.events)
        for value, code in (
            (None, "unknown_event"),
            ({"event": "adapter", "body": []}, "invalid_lifecycle_body"),
            ({"event": "items", "body": [None]}, "invalid_lifecycle_body"),
            ({"event": "withdraw", "body": {}}, "invalid_withdrawal"),
            ({"event": "withdraw", "body": {"sources": [[]]}}, "invalid_withdrawal"),
        ):
            with self.subTest(code=code):
                self.refused(code, state.apply, value)
                self.assertEqual((state.head, state.standing(), state.events), snapshot)

    @staticmethod
    def compose(*components: str) -> Mapping:
        return event("compose", {"schema_version": "1.0.0", "synthetic": True, "name": "adapter:composed",
                                 "components": list(components), "operation": "stack"})

    def test_retirement_propagates_through_composition_and_replays(self):
        logs = [*history(), self.compose("adapter:first", "adapter:second"), event("retire", {"name": "adapter:second"})]
        active = Lifecycle.replay(logs)
        self.assertEqual(active.head, Lifecycle.replay(logs).head)
        self.assertEqual(active.standing()["adapters"]["adapter:composed"], "retired")
        self.assertEqual(active.route("adapter:composed")["use"], "frozen_baseline")
        self.assertIn("adapter_retired", active.route("adapter:composed")["reasons"])
        self.refused("adapter_already_retired", active.apply, logs[-1])

    def test_wrong_base_or_method_refuses_composition_and_continual_child(self):
        items = many()
        split = legacy_split(items)
        study = plan(split)
        active = Lifecycle.replay(history(items))
        active.apply(event("adapter", adapter("adapter:quantized", items, split, study, arm="qlora")))
        head = active.head
        self.refused("incompatible_adapter_parent", active.apply, self.compose("adapter:first", "adapter:quantized"))
        child = adapter("adapter:child", items, split, study, arm="qlora", parent="adapter:first")
        self.refused("incompatible_adapter_parent", active.apply, event("adapter", child))
        self.assertEqual(active.head, head)

    def test_executable_rehearsal_preserves_rollback_and_has_no_raw_examples(self):
        result = rehearse()
        self.assertEqual(result["rollback"]["use"], "frozen_baseline")
        self.assertIn("adapter_retired", result["rollback"]["reasons"])
        self.assertIn("data_withdrawn", result["rollback"]["reasons"])
        self.assertNotIn(b'"context"', canonical(result))
