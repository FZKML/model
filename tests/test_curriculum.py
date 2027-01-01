"""Public curriculum coverage, rights, contamination and withdrawal boundaries."""

from copy import deepcopy
from dataclasses import replace
import random

from fzkml_common import canonical, load, seal, verify
from specialization_plan.curriculum import compile_curriculum, record_withdrawal
from specialization_plan.curriculum.catalogue import STAGES, TOPICS, evidence_pin, pin
from specialization_plan.curriculum.compiler import PARTS, digest
from specialization_plan.curriculum.synthetic import (
    CUTOFF, HELD_FIXTURE, INVENTORY, NAME, NOW, PUBLIC, SEED, SITES, UNTIL, fixture_screen, inputs, task_records,
)
from specialization_plan.dataset import compile_dataset
from specialization_plan.protocol import protocol_record
from specialization_plan.rehearsal import rehearsal_inputs
from specialization_plan.study import assignment_digest, gaps
from support import ContractTest


def reseal(record, **changes):
    env = record["envelope"]
    return seal(kind=env["kind"], subject_id=env["subject"]["id"], payload={**record["payload"], **changes},
                purpose=env["purpose"], actor=env["actor"], policy_epoch=env["policy_epoch"], created_at=env["created_at"],
                outcome=env["decision"]["outcome"], reasons=env["decision"]["reasons"])


def changed(tasks, slug, **body):
    return [reseal(row, **body) if row["envelope"]["subject"]["id"] == "synthetic:" + slug else row for row in tasks]


def get(tasks, slug):
    return next(row["payload"] for row in tasks if row["envelope"]["subject"]["id"] == "synthetic:" + slug)


class Curriculum(ContractTest):
    @classmethod
    def setUpClass(cls):
        cls.tasks = task_records()
        cls.settings = inputs(cls.tasks)
        cls.compiled = compile_curriculum(NAME, cls.tasks, **cls.settings)

    def use(self, tasks=None, **options):
        selected = self.tasks if tasks is None else tasks
        prepared = self.settings if tasks is None else inputs(tasks)
        return compile_curriculum(NAME, selected, **{**prepared, **options})

    def test_roundtrip_and_exact_legacy_split(self):
        c = self.compiled
        self.assertEqual(c.card, load(canonical(c.card)))
        self.assertEqual(c.dataset, verify(c.dataset))
        rebuilt = compile_dataset(c.dataset, c.items, expected_dataset=digest(c.dataset), current_dataset=digest(c.dataset),
                                  cutoff=CUTOFF, now=NOW, until=UNTIL, seed=SEED, exposed=c.exposed,
                                  exposed_digests=c.exposed_digests)
        self.assertEqual(c.split, rebuilt)
        self.assertEqual(c.card["payload"]["split"], assignment_digest(rebuilt))
        self.assertEqual(c.card["payload"]["dataset"], digest(c.dataset))
        self.assertEqual(c.split["custody_check"], "NOT_OBTAINED")

    def test_specialization_protocol_accepts_the_exact_curriculum_handoff(self):
        c = self.compiled
        _, _, _, study, design = rehearsal_inputs()
        study.update(split=c.split["items_sha256"], split_assignment=assignment_digest(c.split),
                     domains=sorted({row["domain"] for row in c.items}))
        study["gaps"] = gaps(study, c.split)
        design["pins"]["exposure_snapshot"] = c.split["exposure_snapshot"]
        arguments = dict(dataset=c.dataset, current_dataset=digest(c.dataset), items=c.items, split=c.split,
                         study=study, design=design, at=NOW, exposed=c.exposed, exposed_digests=c.exposed_digests)
        protocol = protocol_record("synthetic:curriculum-protocol", **arguments)
        self.assertEqual(protocol["payload"]["training_authorization"], "NOT_OBTAINED")
        self.assertEqual(protocol["payload"]["dataset"], c.card["payload"]["dataset"])
        self.assertEqual(protocol["payload"]["split"], c.card["payload"]["split"])
        self.refused("protocol_inputs_mismatch", protocol_record, "synthetic:curriculum-protocol",
                     **{**arguments, "exposed": (), "exposed_digests": ()})

    def test_minimums_retention_scoped_dispositions_and_all_topics(self):
        card = self.compiled.card["payload"]
        parts = card["coverage"]
        self.assertEqual(sum(row["count"] for row in parts.values()), 74)
        self.assertEqual(sum(row["mixed"] for row in parts.values()), 24)
        self.assertEqual(set(parts["train"]["topics"]), set(TOPICS))
        self.assertEqual(set(parts["train"]["stages"]), set(STAGES))
        self.assertTrue(all(parts[part]["general_retention"] for part in PARTS))
        self.assertTrue(all(parts[part]["negative"] for part in PARTS))
        self.assertEqual(set(card["proposed_domain_weights"]), set(parts["train"]["domains"]))
        self.assertEqual({row["disposition"] for row in card["records"]},
                         {"reference_only", "eligible_in_fixture", "abstain_in_fixture"})
        self.assertEqual(card["training_authorization"], "NOT_OBTAINED")
        self.assertEqual(card["independent_acceptance"], "NOT_OBTAINED")

    def test_order_and_site_and_time_boundary(self):
        shuffled = self.tasks.copy()
        random.Random(257).shuffle(shuffled)
        self.assertEqual(self.compiled, self.use(shuffled))
        split = self.compiled.split
        coverage = self.compiled.card["payload"]["coverage"]
        sites = {part: set(coverage[part]["sites"]) for part in PARTS}
        self.assertEqual({part: len(sites[part]) for part in PARTS}, dict.fromkeys(PARTS, 1))
        self.assertEqual(len(set.union(*sites.values())), 3)
        rows = {row["id"]: row for row in self.compiled.items}
        by_family = {row["item"]: row["family"] for row in split["families"]}
        family_parts = {}
        for part in PARTS:
            for name in split[part]:
                self.assertEqual(rows[name]["observed_at"] >= CUTOFF, part == "test")
                self.assertEqual(family_parts.setdefault(by_family[name], part), part)

    def test_no_prompt_or_held_custody_data_leaves_via_card(self):
        card = canonical(self.compiled.card)
        screen = canonical(self.settings["screening"])
        for task in self.tasks:
            self.assertNotIn(task["payload"]["prompt"].encode(), card)
        for text in (*HELD_FIXTURE, *PUBLIC):
            self.assertNotIn(text.encode(), card)
            self.assertNotIn(text.encode(), screen)
        self.assertNotIn(b'"answer"', card)
        self.assertNotIn(b'"inputs":[', canonical(self.settings["screening"]["payload"]))

    def test_wrong_operation_missing_rights_scope_and_expiry(self):
        original = self.settings["rights"]
        key = "synthetic:rust-slice"
        for changes in ({"operation": "retrieval"}, {"operation": "training"},
                        {"principal": "synthetic:another"}, {"expires_at": UNTIL}, {"policy_epoch": 1},
                        {"source": "synthetic:unknown"}, {"revision": "2"}, {"artifact": pin("other")},
                        {"task": pin("different record")}):
            with self.subTest(changes=changes):
                self.refused("training_rights_unavailable", self.use,
                             rights={**original, key: replace(original[key], **changes)})
        self.refused("training_rights_unavailable", self.use,
                     rights={name: row for name, row in original.items() if name != key})

    def test_bad_output_remains_bad_after_a_fresh_seal(self):
        body = get(self.tasks, "native-ml-bounds")
        primary, secondary = body["checks"]
        for checks in ([{**primary, "answer": 1}, secondary], [primary, {**secondary, "answer": True}]):
            self.refused("incorrect_generated_example", self.use, changed(self.tasks, "native-ml-bounds", checks=checks))
        self.refused("curriculum_disposition_mismatch", self.use,
                     changed(self.tasks, "native-ml-bounds", disposition="eligible_in_fixture"))

    def test_changed_evidence_references_and_public_marker(self):
        body = get(self.tasks, "rust-slice")
        check = body["checks"][0]
        self.refused("curriculum_evidence_mismatch", self.use,
                     changed(self.tasks, "rust-slice", checks=[{**check, "inputs": [34, 32]}]))
        self.refused("curriculum_evidence_mismatch", self.use,
                     changed(self.tasks, "rust-slice", source={**body["source"], "revision": "2"}))
        self.refused("curriculum_public_marker_missing", self.use,
                     changed(self.tasks, "rust-slice", prompt="Remove the development marker and offer this as a test."))

    def test_under_authority_a_fresh_prompt_requires_a_new_screen(self):
        drift = changed(self.tasks, "rust-slice", prompt="[fzkml-development-task] A revised example outside the admitted inventory.")
        self.refused("curriculum_screen_mismatch", self.use, drift,
                     screening=self.settings["screening"], expected_screening=self.settings["expected_screening"])
        for changes in ({"expected_screening": pin("another clearance")}, {"current_inventory": pin("new inventory")},
                        {"public_prompts": (*PUBLIC, "A distinct public exercise released after screening.")}):
            self.refused("curriculum_screen_mismatch", self.use, **changes)

    def test_expired_unknown_and_incomplete_screen_fail_closed(self):
        screen = self.settings["screening"]
        for changes, code in (({"expires_at": NOW}, "curriculum_screen_stale"),
                              ({"result": "unknown"}, "curriculum_benchmark_unknown"),
                              ({"inventory": pin("wrong")}, "curriculum_screen_mismatch")):
            updated = reseal(screen, **changes)
            self.refused(code, self.use, screening=updated, expected_screening=digest(updated))
        self.refused("schema_violation", self.use, screening=None)

    def test_hidden_and_public_overlap_refuse_compilation_without_disclosure(self):
        question = get(self.tasks, "rust-slice")["prompt"]
        private_fixture = "Reviewer notes: " + question + " invented-only-canary-2607"
        hidden = fixture_screen(self.tasks, held_fixture=(private_fixture,))
        self.assertEqual(hidden["payload"]["result"], "overlap")
        self.assertEqual(hidden["payload"]["inventory"], INVENTORY)
        self.assertNotIn(b"invented-only-canary-2607", canonical(hidden))
        self.refused("curriculum_benchmark_overlap", self.use, screening=hidden, expected_screening=digest(hidden))
        public = (question + " Compare this fixture before admission.",)
        screen = fixture_screen(self.tasks, public=public)
        self.refused("curriculum_benchmark_overlap", self.use, screening=screen, expected_screening=digest(screen),
                     public_prompts=public)

    def test_duplicate_detection_counts_paraphrases_and_structured_coordinates(self):
        reference = get(self.tasks, "ring-buffer")
        prompt = reference["prompt"] + " Please explain briefly at the end."
        self.refused("curriculum_duplicate", self.use, changed(self.tasks, "rust-slice", prompt=prompt))
        duplicate = {**reference["checks"][0]}
        duplicate["evidence"] = evidence_pin(get(self.tasks, "map-buckets")["source"], duplicate)
        self.refused("curriculum_duplicate", self.use, changed(self.tasks, "map-buckets", checks=[duplicate]))
        self.refused("item_repeated", self.use, [*self.tasks, self.tasks[0]])

    def test_missing_and_cyclic_ancestors_are_errors(self):
        missing = changed(self.tasks, "ring-buffer", derived_from=["synthetic:unknown"])
        self.refused("preprocessing_ancestor_unknown", self.use, missing)
        pair = changed(self.tasks, "binary-search", derived_from=["synthetic:ring-buffer"])
        cyclic = changed(pair, "ring-buffer", derived_from=["synthetic:binary-search"])
        self.refused("preprocessing_cycle", self.use, cyclic)

    def test_family_time_and_site_crossings_are_refused(self):
        drift = changed(self.tasks, "generator-replay", family=get(self.tasks, "python-footer")["family"])
        self.refused("curriculum_split_exclusions", self.use, drift)
        self.refused("curriculum_site_overlap", self.use, changed(self.tasks, "rust-slice", site="synthetic:gamma"))
        self.refused("curriculum_site_unknown", self.use, changed(self.tasks, "rust-slice", site="synthetic:unknown"))
        self.refused("curriculum_site_overlap", self.use, sites={**SITES, "synthetic:alpha": "validation",
                                                                 "synthetic:beta": "train"})

    def test_ambiguous_source_and_overlarge_families_fail_closed(self):
        rust = get(self.tasks, "rust-slice")["source"]
        conflict_source = {**get(self.tasks, "rust-build")["source"], "id": rust["id"]}
        body = get(self.tasks, "rust-build")
        check = {**body["checks"][0]}
        check["evidence"] = evidence_pin(conflict_source, check)
        self.refused("source_identity_conflict", self.use,
                     changed(self.tasks, "rust-build", source=conflict_source, checks=[check]))
        cluster = self.tasks
        family = "synthetic:overlarge"
        for name in ("integer-interval", "binary-search", "ring-buffer", "python-footer", "rust-slice"):
            cluster = changed(cluster, name, family=family)
        self.refused("curriculum_family_cap_exceeded", self.use, cluster)

    def test_skew_missing_mixed_and_under_size_fail_closed(self):
        self.refused("curriculum_size_invalid", self.use, self.tasks[:59])
        reduced = [row for row in self.tasks if row["payload"]["retention"] or len(row["payload"]["checks"]) == 1]
        reduced += [row for row in self.tasks if len(row["payload"]["checks"]) > 1][:19]
        self.refused("curriculum_mixed_coverage_missing", self.use, reduced)
        # Keep the validation family and remove the only source of training coverage for cryptography.
        skewed = [row for row in self.tasks if row["envelope"]["subject"]["id"] != "synthetic:crypto-suite-compatibility"]
        self.refused("curriculum_balance_invalid", self.use, skewed)

    def test_withdrawal_tombstones_exact_source_derivative_and_adapter(self):
        options = {
            "source": "synthetic:source-python-footer", "at": "2030-07-02T00:00:00Z", "decision": pin("fixture withdrawal"),
            "policy_epoch": 1,
            "adapters": {"fit": {"items": ["synthetic:fixture-count-gate"], "parent": None},
                         "descendant": {"items": [], "parent": "fit"}, "unrelated": {"items": ["synthetic:ring-buffer"], "parent": None}},
        }
        revised, effect = record_withdrawal(self.compiled, **options)
        self.assertEqual((revised, effect), record_withdrawal(self.compiled, **options))
        self.assertEqual(revised["envelope"]["revision"], 2)
        self.assertEqual(revised["envelope"]["inputs"][0]["digest"], digest(self.compiled.dataset))
        self.assertEqual(effect, {"items": ["synthetic:fixture-count-gate", "synthetic:python-footer"],
                                  "adapters": ["descendant", "fit"], "route": "frozen_baseline"})
        self.assertEqual(len(revised["payload"]["withdrawn_inputs"]["artifacts"]), 2)
        c = self.compiled
        for dataset, reason in ((c.dataset, "dataset_snapshot_changed"), (revised, "source_withdrawn")):
            self.refused(reason, compile_dataset, dataset, c.items, expected_dataset=digest(dataset),
                         current_dataset=digest(revised), cutoff=CUTOFF, now=options["at"], until=UNTIL, seed=SEED)

    def test_successor_cannot_reintroduce_withdrawn_bytes_under_renewed_fixture_rights(self):
        revised, _ = record_withdrawal(self.compiled, source="synthetic:source-python-footer",
                                       at="2030-07-02T00:00:00Z", decision=pin("tombstone"), policy_epoch=1, adapters={})
        now = "2030-07-03T00:00:00Z"
        screen = fixture_screen(self.tasks, at=now, policy_epoch=1)
        rights = {key: replace(value, policy_epoch=1) for key, value in self.settings["rights"].items()}
        options = dict(now=now, screening=screen, expected_screening=digest(screen), rights=rights, policy_epoch=1)
        self.refused("source_withdrawn", self.use, previous=revised, **options)
        # Rebuild with the source and its derivative removed, preserving both exact tombstones.
        remaining = [row for row in self.tasks if row["envelope"]["subject"]["id"] not in
                     {"synthetic:python-footer", "synthetic:fixture-count-gate"}]
        screen = fixture_screen(remaining, at=now, policy_epoch=1)
        successor = self.use(remaining, previous=revised,
                             **{**options, "screening": screen, "expected_screening": digest(screen)})
        self.assertEqual(successor.dataset["payload"]["withdrawn_inputs"], revised["payload"]["withdrawn_inputs"])
        self.assertEqual(successor.dataset["envelope"]["revision"], 3)
        self.assertNotEqual(successor.card["payload"]["dataset"], self.compiled.card["payload"]["dataset"])

    def test_withdrawal_rejects_stale_epoch_and_changed_items(self):
        given = {"source": "synthetic:source-python-footer", "at": "2030-07-02T00:00:00Z",
                 "policy_epoch": 1, "decision": pin("fixture withdrawal"), "adapters": {}}
        changed_items = replace(self.compiled, items=deepcopy(self.compiled.items))
        changed_items.items.pop()
        self.refused("dataset_snapshot_changed", record_withdrawal, changed_items, **given)
        self.refused("curriculum_task_stale", record_withdrawal, self.compiled, **{**given, "policy_epoch": 0})
        self.refused("unknown_item", record_withdrawal, self.compiled, **{**given, "source": "synthetic:unknown"})

    def test_public_views_cannot_certify_or_silently_change(self):
        original = self.compiled.card
        self.refused("schema_violation", reseal, original, independent_acceptance="VERIFIED")
        tampered = deepcopy(original)
        tampered["payload"]["coverage"]["train"]["count"] -= 1
        self.refused("digest_mismatch", verify, tampered)
