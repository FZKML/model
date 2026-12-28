"""A specialization study that cannot run itself (#171)."""

import json

from specialization_support import CUTOFF, EARLY, LATE, NOW, UNTIL, arm, digest, item, study, text
from support import ContractTest

from specialization_plan import compile_split, gaps, invalidated, promotion_gaps, sketch
from specialization_plan.split import alike

PERMISSION = ["custody_check_not_obtained", "independent_review_not_obtained", "owner_authorization_not_obtained"]


def split(items, exposed=(), **changes):
    return compile_split(items, **{"exposed": exposed, "cutoff": CUTOFF, "now": NOW, "until": UNTIL, "seed": 1, **changes})


def reasons(found):
    return {row["id"].removeprefix("item:"): row["reasons"] for row in found["excluded"]}


def many():
    return [item(f"early-{number}") for number in range(40)] + [item(f"late-{number}", observed_at=LATE) for number in range(5)]


class Sketches(ContractTest):
    def test_reworded_and_contained_texts_are_alike(self):
        words = text("a", 60).split()
        words[30] = "changed"
        self.assertTrue(alike(sketch(text("a", 60)), sketch(" ".join(words))))
        self.assertTrue(alike(sketch(text("a", 400)), sketch(text("a", 200))))
        self.assertFalse(alike(sketch(text("a", 400)), sketch(text("b", 400))))
        self.assertFalse(alike(sketch(text("a", 400)), sketch(text("b", 10))))
        self.assertEqual((sketch(""), len(sketch(text("a", 400)))), ([], 128))
        self.assertFalse(alike(sketch("one two"), sketch("one two")))

    def test_a_full_sketch_says_nothing_beyond_its_last_mark(self):
        self.assertTrue(alike(sketch(text("a", 1600)), sketch(text("a", 200))))
        full = [f"{number:016x}" for number in range(128)]
        self.assertFalse(alike(full, [f"f{number:015x}" for number in range(8)]))


class Splits(ContractTest):
    def test_each_item_has_one_place_and_time_divides_them(self):
        found = split(many())
        self.assertEqual(found["excluded"], [])
        self.assertEqual(found["test"], [f"item:late-{number}" for number in range(5)])
        self.assertTrue(found["train"] and found["validation"])
        self.assertEqual(sorted(found["train"] + found["validation"] + found["test"]), sorted(row["id"] for row in many()))
        self.assertEqual(found, split(reversed(many())))
        self.assertNotEqual(found["validation"], split(many(), seed=2)["validation"])

    def test_a_group_is_never_divided(self):
        copies = {
            "source": item("copy", source="source:late", observed_at=EARLY),
            "content": item("copy", content_sha256=digest(text("late")), rights={**item("late")["rights"]}),
            "words": item("copy", text("late") + " and more"),
            "ancestor": item("copy", derived_from=["item:late"]),
        }
        for how, copy in copies.items():
            found = split([*many(), item("late", observed_at=LATE), copy])
            self.assertEqual(reasons(found), {"copy": ["spans_the_cutoff"], "late": ["spans_the_cutoff"]}, how)

    def test_an_excluded_copy_still_ties_its_group(self):
        found = split([item("late", observed_at=LATE), item("copy", text("late"), rights=None)])
        self.assertEqual(found["test"], [])

    def test_children_of_one_unknown_parent_stay_together(self):
        found = split([item("a", derived_from=["item:lost"]), item("b", derived_from=["item:lost"], observed_at=LATE)])
        self.assertEqual(reasons(found), {name: ["ancestor_unknown", "spans_the_cutoff"] for name in "ab"})

    def test_what_may_not_train_is_left_out(self):
        right = item("a")["rights"]
        for change, reason in (
            ({"rights": None}, "rights_missing"), ({"rights": {**right, "operation": "training"}}, "rights_missing"),
            ({"rights": {**right, "artifact_digest": digest("other")}}, "rights_missing"),
            ({"rights": {**right, "expires_at": UNTIL}}, "rights_too_short"), ({"disclosure": "partial"}, "provenance_unknown"),
            ({"reviewer": None}, "reviewer_missing"), ({"exposed": True}, "exposed_task"), ({"withdrawn": True}, "withdrawn"),
            ({"derived_from": ["item:lost"]}, "ancestor_unknown"), ({"sketch": []}, "too_short_to_compare"),
        ):
            self.assertEqual(reasons(split([item("a", **change)])), {"a": [reason]})
        self.assertEqual(reasons(split([item("a", observed_at="2026-07-01T00:00:00Z")])), {"a": ["from_the_future"]})

    def test_a_public_task_never_trains(self):
        found = split([item("a", text("task") + " with words around it"), item("b")], exposed=[sketch(text("task"))])
        self.assertEqual(reasons(found), {"a": ["exposed_task"]})

    def test_a_child_needs_what_its_ancestors_need(self):
        chain = [item("a", withdrawn=True), item("b", derived_from=["item:a"]), item("c", derived_from=["item:b"])]
        self.assertEqual(reasons(split(chain)), {"a": ["withdrawn"], "b": ["ancestor_withdrawn"], "c": ["ancestor_withdrawn"]})
        chain[0] = item("a", rights=None)
        self.assertEqual(reasons(split(chain))["c"], ["rights_missing"])

    def test_bad_input_is_refused(self):
        self.refused("no_items", split, [])
        self.refused("item_repeated", split, [item("a"), item("a")])
        self.refused("invalid_window", split, [item("a")], now=UNTIL)
        for change in ({"text": "x"}, {"domain": "poetry"}, {"kind": "weights"}):
            self.refused("invalid_item", split, [item("a", **change)])
        self.refused("invalid_sketch", split, [item("a", sketch=["b", "a"])])

    def test_the_plan_has_no_sketch_and_pins_its_items(self):
        found = split(many())
        self.assertNotIn(many()[0]["sketch"][0], json.dumps(found))
        self.assertNotEqual(found["items_sha256"], split([*many()[1:], item("early-0", revision="2")])["items_sha256"])


class Studies(ContractTest):
    def setUp(self):
        self.split = split(many())

    def found(self, **changes):
        return sorted(set(gaps({**study(self.split), **changes}, self.split)) - set(PERMISSION))

    def test_a_complete_plan_still_waits_for_people(self):
        self.assertEqual(gaps(study(self.split), self.split), PERMISSION)

    def test_an_open_point_is_named(self):
        arms = study(self.split)["arms"]
        margin = study(self.split)["metrics"]
        for change, expected in (
            ({"split": None}, ["split_not_pinned"]), ({"split": digest("x")}, ["split_not_pinned"]),
            ({"arms": arms[:1]}, ["arm_missing:retrieval"]), ({"arms": [*arms, arm("tools")]}, ["arm_repeated"]),
            ({"arms": [*arms[:3], arm("lora", adapter_base=digest("other"))]}, ["adapter_base_mismatch:lora"]),
            ({"arms": [*arms[:3], arm("lora", adapter_tokenizer=digest("other"))]}, ["adapter_tokenizer_mismatch:lora"]),
            ({"arms": [*arms[:3], arm("lora", training_code=None)]}, ["unpinned:lora:training_code"]),
            ({"arms": [*arms[:3], arm("lora", target_modules=[])]}, ["unpinned:lora:target_modules"]),
            ({"arms": [*arms[:2], arm("tools", rank=4)]}, ["adapter_in_untrained_arm:tools"]),
            ({"arms": [*arms[:2], arm("tools", base=digest("other"))]}, ["arms_differ_in_base"]),
            ({"seeds": [1, 2]}, ["too_few_seeds"]), ({"seeds": [1, 1, 2]}, ["too_few_seeds"]),
            ({"metrics": margin[1:]}, ["metric_missing:calibration"]),
            ({"metrics": [{**margin[0], "margin": None}, *margin[1:]]}, ["margin_missing:calibration"]),
            ({"gates": ["critical_controls", "mandatory_calculations"]}, ["gate_missing:unauthorized_actions"]),
            ({"budget": {"device_hours": None}}, ["budget_missing:device_hours"]), ({"frozen_baseline": None}, ["rollback_missing"]),
        ):
            self.assertEqual(self.found(**change), expected)
        empty = split([item("a", rights=None)])
        self.assertEqual(sorted(set(gaps(study(empty), empty)) - set(PERMISSION)), ["no_test_items", "no_train_items", "no_validation_items"])


class Withdrawal(ContractTest):
    ITEMS = [item("a"), item("b", derived_from=["item:a"]), item("c")]
    ADAPTERS = {
        "one": {"items": ["item:b"], "parent": None}, "two": {"items": ["item:c"], "parent": "one"},
        "three": {"items": ["item:c"], "parent": None}, "four": {"items": ["item:c"], "parent": "two"},
    }

    def test_everything_that_saw_it_falls(self):
        self.assertEqual(invalidated(["item:a"], self.ITEMS, self.ADAPTERS), {
            "items": ["item:a", "item:b"], "adapters": ["four", "one", "two"], "route": "frozen_baseline"})
        self.assertEqual(invalidated([], self.ITEMS, self.ADAPTERS), {"items": [], "adapters": [], "route": "unchanged"})

    def test_what_nobody_can_trace_falls_too(self):
        for made in ({"items": ["item:lost"], "parent": None}, {"items": ["item:c"], "parent": "lost"}):
            self.assertEqual(invalidated([], self.ITEMS, {"odd": made})["adapters"], ["odd"])
        self.refused("unknown_item", invalidated, ["item:lost"], self.ITEMS, {})

    def test_no_adapter_is_promoted_here(self):
        good = {"name": "three", "format": "safetensors", "qualification": digest("three"), "build": digest("three")}
        fallen = invalidated(["item:a"], self.ITEMS, self.ADAPTERS)
        self.assertEqual(promotion_gaps(good, fallen), ["promotion_belongs_to_the_ledger"])
        for change, reason in (
            ({"name": "two"}, "training_data_withdrawn"), ({"format": "pickle"}, "unsafe_format"),
            ({"qualification": None}, "not_qualified"), ({"qualification": digest("base")}, "qualified_for_another_build"),
        ):
            self.assertEqual(set(promotion_gaps({**good, **change}, fallen)), {"promotion_belongs_to_the_ledger", reason})
