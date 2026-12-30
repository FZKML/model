"""Items, splits, studies and adapters through a withdrawal, on invented records (#171)."""

from fzkml_common import seal, verify
from specialization_support import CUTOFF, LATE, NOW, UNTIL, arm, digest, item, study, text
from support import ACTOR, NOW as SEALED, ContractTest

from specialization_plan import Lifecycle, adapter_manifest, adapter_problems, assignment_digest, compile_split, gaps, lineage
from specialization_plan.split import sketch

USED = {"device_hours": 1, "memory_bytes": 1, "storage_bytes": 1, "cost_micros": 1}
FILES = {"adapter_config.json": digest("config"), "adapter_model.safetensors": digest("weights")}


def many(prefix="", **changes):
    return [item(f"{prefix}early-{n}", **changes) for n in range(40)] + [
        item(f"{prefix}late-{n}", observed_at=LATE, **changes) for n in range(4)]


def split(items):
    return compile_split(items, exposed=[], cutoff=CUTOFF, now=NOW, until=UNTIL, seed=1)


def plan(parts, **changes):
    return study(parts, budget={name: 10 for name in USED}, **changes)


def adapter(name, items, parts, whole, chosen=None, **changes):
    chosen = parts["train"][:5] if chosen is None else chosen
    settings = {"arm": "lora", "seed": 1, "files": FILES, "used": USED, **changes}
    return adapter_manifest(name, study=whole, split=parts, items=[row for row in items if row["id"] in chosen], **settings)


def event(kind, body):
    return {"event": kind, "body": body}


def history(items=None):
    """One of everything, and an adapter that is built on another one."""
    items = many() if items is None else items
    parts = split(items)
    whole = plan(parts)
    first = adapter("adapter:first", items, parts, whole)
    second = adapter("adapter:second", items, parts, whole, parts["train"][5:8], parent="adapter:first")
    return [event("items", items), event("split", parts), event("study", whole), event("adapter", first), event("adapter", second)]


class Manifests(ContractTest):
    def setUp(self):
        self.items = many()
        self.split = split(self.items)
        self.study = plan(self.split)
        self.made = adapter("adapter:a", self.items, self.split, self.study)

    def problems(self, made=None, whole=None):
        return adapter_problems(made or self.made, whole or self.study, self.split, self.items)

    def test_a_planned_adapter_has_no_problem_and_is_never_qualified(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual((self.made["synthetic"], self.made["qualification"]), (True, None))

    def test_the_same_inputs_give_the_same_build(self):
        again = adapter("adapter:a", self.items[::-1], self.split, self.study)
        self.assertEqual(again, self.made)
        self.assertNotEqual(adapter("adapter:a", self.items, self.split, self.study, seed=2)["build_sha256"], self.made["build_sha256"])

    def test_an_edit_shows_in_the_build(self):
        self.assertEqual(self.problems({**self.made, "seed": 2}), ["build_mismatch"])

    def test_every_difference_from_the_plan_is_named(self):
        def made(**changes):
            return adapter("adapter:a", self.items, self.split, self.study, **changes)

        self.assertEqual(self.problems(made(seed=9)), ["seed_not_planned"])
        self.assertEqual(self.problems(made(chosen=[])), ["trained_on_nothing"])
        self.assertEqual(self.problems(made(chosen=self.split["test"][:1])), ["trained_on_held_item"])
        self.assertEqual(self.problems(made(chosen=self.split["validation"][:1])), ["trained_on_held_item"])
        self.assertEqual(self.problems(made(files={**FILES, "adapter_model.bin": digest("pickle")})), ["unexpected_files"])
        self.assertEqual(self.problems(made(used={**USED, "device_hours": 11})), ["budget_exceeded:device_hours"])
        less = {name: used for name, used in USED.items() if name != "device_hours"}
        self.assertEqual(self.problems(made(used=less)), ["budget_unknown:device_hours"])

    def test_an_excluded_or_unknown_item_is_named(self):
        items = [*self.items, item("no-rights", rights=None)]
        parts = split(items)
        whole = plan(parts)
        self.assertEqual(adapter_problems(adapter("a", items, parts, whole, ["item:no-rights"]), whole, parts, items), [
            "trained_on_excluded_item"])
        stranger = [*items, item("stranger")]
        self.assertEqual(adapter_problems(adapter("a", stranger, parts, whole, ["item:stranger"]), whole, parts, items), [
            "trained_on_unknown_item"])
        # The right name with another content is another item.
        name = self.split["train"][0]
        changed = [item(name.removeprefix("item:"), "another text"), *(row for row in self.items if row["id"] != name)]
        self.assertEqual(self.problems(adapter("a", changed, self.split, self.study, [name])), ["trained_on_unknown_item"])

    def test_the_way_back_has_to_be_the_planned_one(self):
        for changes in ({"frozen_baseline": digest("other")}, {"frozen_baseline": None}):
            made = adapter("a", self.items, self.split, {**self.study, **changes})
            self.assertEqual(self.problems(made), ["plan_mismatch", "rollback_missing"])

    def test_another_plan_or_pin_does_not_fit(self):
        arms = [arm(name) for name in ("baseline", "retrieval", "tools", "qlora")] + [arm("lora", rank=8)]
        other = {**self.study, "arms": arms}
        self.assertEqual(self.problems(whole=other), ["pin_mismatch:rank", "plan_mismatch"])

    def test_only_trained_arms_make_an_adapter(self):
        for name in ("baseline", "retrieval", "tools", "unknown"):
            self.refused("arm_not_trained", adapter, "adapter:a", self.items, self.split, self.study, arm=name)

    def test_the_lineage_names_each_item_without_its_sketch(self):
        found = lineage(self.items)
        self.assertEqual(found["items_sha256"], self.split["items_sha256"])
        self.assertEqual(len(found["items"]), 44)
        self.assertNotIn("sketch", found["items"][0])
        self.assertEqual(lineage(self.items[::-1]), found)


class Withdrawals(ContractTest):
    def test_everything_is_planned_and_nothing_is_used(self):
        found = Lifecycle.replay(history())
        self.assertEqual({state for group in found.standing().values() for state in group.values()}, {"planned"})
        self.assertEqual(found.route("adapter:first"), {"use": "frozen_baseline", "reasons": ["not_qualified", "synthetic"]})
        self.refused("unknown_manifest", found.route, "adapter:none")

    def test_a_withdrawal_fells_the_whole_chain(self):
        events = history()
        gone = events[3]["body"]["trained_on"][0]["id"]
        found = Lifecycle.replay([*events, event("withdraw", {"sources": [gone.replace("item:", "source:")]})])
        self.assertEqual({state for group in found.standing().values() for state in group.values()}, {"invalidated"})
        for name in ("adapter:first", "adapter:second"):
            self.assertEqual(found.route(name)["reasons"][0], "data_withdrawn")
            self.assertEqual(found.route(name)["use"], "frozen_baseline")
        # Nothing new can rest on what fell.
        for old in events[1:3]:
            self.refused("manifest_invalidated", found.apply, old)
        self.refused("manifest_invalidated", found.apply, event("adapter", {**events[3]["body"], "name": "adapter:third"}))

    def test_an_adapter_that_did_not_see_the_item_falls_with_the_plan(self):
        events = history()
        unseen = next(name for name in events[1]["body"]["train"] if name not in {
            row["id"] for made in events[3:] for row in made["body"]["trained_on"]})
        found = Lifecycle.replay([*events, event("withdraw", {"sources": [unseen.replace("item:", "source:")]})])
        self.assertEqual(set(found.standing()["adapters"].values()), {"invalidated"})

    def test_another_study_stands_unless_it_holds_the_same_content(self):
        apart = many("other-")
        parts = split(apart)
        whole = plan(parts)
        made = adapter("adapter:x", apart, parts, whole)
        separate = [event("items", apart), event("split", parts), event("study", whole), event("adapter", made)]
        withdraw = event("withdraw", {"sources": ["source:early-0"]})
        found = Lifecycle.replay([*history(), *separate, withdraw])
        self.assertEqual(found.standing()["adapters"], {
            "adapter:first": "invalidated", "adapter:second": "invalidated", "adapter:x": "planned"})
        # The same text, or most of it, under another name and another source.
        words = text("early-0").split()
        for body in (text("early-0"), " ".join([*words[:30], "a", "few", "other", "words"])):
            renamed = [*apart, item("copied", body)]
            parts = split(renamed)
            found = Lifecycle.replay([*history(), event("items", renamed), event("split", parts), event("study", plan(parts)), withdraw])
            self.assertEqual(set(found.standing()["studies"].values()), {"invalidated"})

    def test_a_withdrawal_follows_a_copy_into_another_manifest(self):
        # The copy has a child there, and that child has a copy in a third manifest.
        second = [item("copy", text("early-0")), item("child", derived_from=["item:copy"])]
        third = [item("far", text("child"))]
        # The third one comes first, so one pass over the manifests would miss it.
        found = Lifecycle.replay([
            event("items", third), event("items", second), event("items", many()), event("withdraw", {"sources": ["source:early-0"]})])
        self.assertEqual(sorted(found.standing()["items"].values()), ["invalidated"] * 3)

    def test_an_adapter_falls_with_its_parent_from_another_study(self):
        apart = many("other-")
        parts = split(apart)
        whole = plan(parts)
        heir = adapter("adapter:x", apart, parts, whole, parent="adapter:first")
        found = Lifecycle.replay([
            *history(), event("items", apart), event("split", parts), event("study", whole), event("adapter", heir),
            event("withdraw", {"sources": ["source:early-0"]})])
        self.assertEqual(found.standing()["adapters"]["adapter:x"], "invalidated")
        self.assertEqual(found.standing()["studies"][heir["study_sha256"]], "planned")

    def test_a_child_item_falls_with_its_parent(self):
        items = [*many(), item("young", derived_from=["item:early-0"])]
        found = Lifecycle.replay([event("items", items), event("withdraw", {"sources": ["source:early-0"]})])
        self.refused("content_withdrawn", found.apply, event("items", [item("again", text("young"))]))

    def test_withdrawn_content_cannot_come_back(self):
        found = Lifecycle.replay([*history(), event("withdraw", {"sources": ["source:early-0"]})])
        words = text("early-0").split()
        for back in (
            item("early-0"),  # As it was.
            item("new-name", text("early-0")),  # The same content.
            item("reworded", " ".join([*words[:30], "a", "few", "other", "words"])),  # Most of the same words.
            item("new-text", source="source:early-0"),  # Another content from a source that was taken back.
        ):
            self.refused("content_withdrawn", found.apply, event("items", [back]))
        found.apply(event("items", [item("unrelated")]))

    def test_a_new_study_without_the_source_is_possible(self):
        found = Lifecycle.replay([*history(), event("withdraw", {"sources": ["source:early-0"]})])
        for step in history([row for row in many() if row["source"] != "source:early-0"])[:3]:
            found.apply(step)
        self.assertEqual(sorted(found.standing()["studies"].values()), ["invalidated", "planned"])


class Order(ContractTest):
    def test_each_step_needs_the_one_before(self):
        events = history()
        for at in range(1, 5):
            self.refused("unknown_manifest", Lifecycle.replay(events[:at - 1]).apply, events[at])
        self.refused("adapter_repeated", Lifecycle.replay(events).apply, events[3])
        self.refused("unknown_source", Lifecycle.replay(events).apply, event("withdraw", {"sources": ["source:nobody"]}))
        self.refused("unknown_source", Lifecycle.replay(events).apply, event("withdraw", {"sources": []}))

    def test_a_refused_event_leaves_no_trace(self):
        found = Lifecycle.replay(history())
        head, count, before = found.head, len(found.events), found.standing()
        self.refused("unknown_event", found.apply, event("restore", {}))
        self.refused("unknown_event", found.apply, {**event("withdraw", {"sources": ["source:early-0"]}), "by": "me"})
        self.refused("adapter_not_as_planned", found.apply, event("adapter", {**found.events[3]["body"], "name": "adapter:third"}))
        self.assertEqual((found.head, len(found.events), found.standing()), (head, count, before))

    def test_an_incomplete_study_makes_no_adapter(self):
        events = history()
        self.refused("study_incomplete", Lifecycle.replay(events[:2]).apply, event("study", {**events[2]["body"], "frozen_baseline": None}))

    def test_the_same_history_gives_the_same_head(self):
        events = [*history(), event("withdraw", {"sources": ["source:early-0"]})]
        found = Lifecycle.replay(events)
        self.assertEqual((Lifecycle.replay(found.events).head, Lifecycle.replay(found.events).standing()), (found.head, found.standing()))
        self.assertNotEqual(Lifecycle.replay(events[:-1]).head, found.head)

    def test_a_later_change_to_an_input_changes_nothing(self):
        events = history()
        found = Lifecycle.replay(events)
        events[2]["body"]["split"] = digest("another split")
        found.apply(event("withdraw", {"sources": ["source:early-0"]}))
        self.assertEqual(set(found.standing()["adapters"].values()), {"invalidated"})

    def test_a_sketch_alone_recognizes_a_copy(self):
        self.assertEqual(sketch(text("early-0")), item("early-0")["sketch"])


class MatchedComparison(ContractTest):
    def setUp(self):
        self.items = many()
        self.parts = split(self.items)
        self.plan = plan(self.parts, schema_version="1.1.0", split_assignment=assignment_digest(self.parts))
        self.ledger = Lifecycle.replay([event("items", self.items)])

    def test_exact_split_binds_the_study_and_adapter(self):
        changed = {**self.parts, "seed": 2}
        self.assertIn("split_assignment_mismatch", gaps(self.plan, changed))
        made = adapter("adapter:bound", self.items, self.parts, self.plan)
        self.assertEqual(adapter_problems(made, self.plan, changed, self.items), ["split_assignment_mismatch"])
        self.assertEqual(adapter_problems(made, self.plan, self.parts, self.items), [])

    def test_versioned_plan_seals_and_requires_a_pin_to_replay(self):
        record = seal(
            kind="specialization.study", subject_id="synthetic:matched-study", purpose="evidence",
            actor=ACTOR, policy_epoch=0, created_at=SEALED, payload={**self.plan, "gaps": gaps(self.plan, self.parts)},
        )
        verify(record)
        missing = {key: value for key, value in self.plan.items() if key != "split_assignment"}
        self.assertIn("split_assignment_missing", gaps(missing, self.parts))
        historical = {**missing, "schema_version": "1.0.0"}
        self.assertNotIn("split_assignment_missing", gaps(historical, self.parts))

    def test_existing_split_cannot_be_substituted(self):
        self.ledger.apply(event("split", self.parts))
        self.ledger.apply(event("study", self.plan))
        another = compile_split(self.items, exposed=[], cutoff=CUTOFF, now=NOW, until=UNTIL, seed=2)
        head = self.ledger.head
        self.refused("split_already_pinned", self.ledger.apply, event("split", another))
        self.assertEqual(self.ledger.head, head)
        self.ledger.apply(event("adapter", adapter("adapter:bound", self.items, self.parts, self.plan)))

    def test_tampered_held_out_assignment_cannot_be_registered(self):
        held = self.parts["test"][0]
        changed = {**self.parts, "train": [*self.parts["train"], held], "test": self.parts["test"][1:]}
        self.refused("split_assignment_invalid", self.ledger.apply, event("split", changed))

    def test_external_exposure_can_exclude_an_item_but_never_move_it(self):
        exposed = self.parts["train"][0]
        private = next(row["sketch"] for row in self.items if row["id"] == exposed)
        another = compile_split(self.items, exposed=[private], cutoff=CUTOFF, now=NOW, until=UNTIL, seed=1)
        self.assertIn({"id": exposed, "reasons": ["exposed_task"]}, another["excluded"])
        self.ledger.apply(event("split", another))

    def test_matched_dependencies_and_unique_settings(self):
        duplicate = [{"name": "learning_rate", "value": "0.001"}, {"name": "learning_rate", "value": "0.002"}]
        changed = {
            **self.plan, "arms": [
                arm("baseline"), arm("retrieval", tokenizer=digest("other tokenizer")),
                arm("lora", runtime=digest("other runtime"), hyperparameters=duplicate),
            ],
            "metrics": [*self.plan["metrics"], {**self.plan["metrics"][0], "margin": "0.10"}],
        }
        self.assertTrue({
            "arms_differ_in_tokenizer", "arms_differ_in_runtime", "hyperparameter_repeated:lora", "metric_repeated",
        } <= set(gaps(changed, self.parts)))
