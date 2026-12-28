"""What a replayed trial would have asked of one host (#146). Layouts, hosts, times and answers are invented."""

import unittest
from dataclasses import replace
from typing import Any

from capacity_support import cell, host, layout, unified
from fzkml_common import Record, canonical, load
from scorecard.practice import make
from support import ContractTest, digest
from trial_replay import BASELINE, Load, Review, service, solve
from trial_support import Trials
from trust_support import T0, T1

MEAN, TESTS, PRIVACY = make("mandatory_calculation", 1), make("regression_detection", 1), make("privacy_security", 1)
TASKS = [MEAN, TESTS, PRIVACY]
LOAD = Load(sequences=2, batch_tokens=512, most_waiting=2, gap_ms=0)
ROW = 256  # 2 layers x 2 (keys, values) x 4 heads x 8 numbers x 2 bytes.
CONTEXT = 4096 * ROW
FIXED = 1_151_200  # Weights, engine and activations of the layout in capacity_support.


class ServiceCase(ContractTest):
    @classmethod
    def setUpClass(cls) -> None:
        cls.trials = Trials()
        cls.addClassCleanup(cls.trials.close)
        cls.alpha, cls.beta = cls.trials.worlds["alpha"], cls.trials.worlds["beta"]
        cls.plan = cls.trials.plan(TASKS)
        cls.done = cls.trials.replay(TASKS, {
            "alpha": {
                MEAN.id: [
                    cls.alpha.step(answer=TimeoutError(), elapsed_ms=4000, load_ms=900),
                    cls.alpha.step(solve(MEAN.prompt), given=100, made=10, elapsed_ms=1000, load_ms=900, generation_ms=400),
                ],
                TESTS.id: [cls.alpha.step(given=50, made=5, elapsed_ms=500, generation_ms=100)],
                PRIVACY.id: [cls.alpha.step(given=100, made=20, elapsed_ms=2000)],
            },
            "beta": {MEAN.id: [cls.beta.step(given=10, made=1, elapsed_ms=300)]},
        }, {"alpha": {MEAN.id: Review(60, 40), TESTS.id: Review(30, 20), PRIVACY.id: Review(15, 0)}, "beta": {MEAN.id: Review(None, None)}}, cls.plan)

    def layouts(self, **changes: Any) -> dict[str, Record]:
        return {arm["id"]: layout(**{"build": arm["build"], **changes}) for arm in self.plan["payload"]["arms"]}

    def look(self, machine: Record | None = None, layouts: Any = None, load: Load = LOAD, **options: Any) -> dict[str, dict[str, Any]]:
        record = service(options.get("plan", self.plan), options.get("done", self.done), layouts or self.layouts(), machine or host(), load, now=T1)
        self.record = record
        return {arm["id"]: arm for arm in record["payload"]["arms"]}


class ByHand(ServiceCase):
    def test_one_arm(self) -> None:
        found = self.look()["alpha"]
        self.assertEqual(found["starts"], {"cold": 1, "warm": 3, "unknown": 0})
        self.assertEqual(found["latency_ms"], {"cold": {"count": 1, "median": 4000, "p95": 4000}, "warm": {"count": 3, "median": 1000, "p95": 2000}})
        self.assertEqual(found["load_ms"], {"count": 1, "median": 900, "p95": 900})
        # 10 + 5 tokens in 400 + 100 ms. The answer without a generation time is left out of both.
        self.assertEqual(found["output_tokens_per_1000_seconds"], {"count": 2, "value": 30_000})
        self.assertEqual(found["failures"], {"failed_attempts": 1, "retries": 1, "tasks_without_answer": 0})
        self.assertEqual(found["abstained"], 2)
        self.assertEqual(found["review"], {"count": 3, "unreviewed": 0, "seconds": {"known": 105, "missing": 0}, "seconds_per_answer": 35})
        # One attempt has an unknown cost, so the share of reviews is unknown too.
        self.assertEqual((found["cost_micros"]["attempts"], found["cost_micros"]["review_share_basis_points"]), ({"known": 120 + 60 + 140, "missing": 1}, None))
        self.assertEqual(found["cost_per_verified"], {"value": None, "withheld": "no_independent_decision"})

    def test_memory_and_waiting(self) -> None:
        """All three arrive at once and two run. Blocks of 256 tokens: 100, 50 and 100 given with 256 to make are 512 each."""
        found = self.look()["alpha"]
        self.assertEqual((found["capacity"]["status"], found["capacity"]["fits"], found["capacity"]["most_sequences"]), ("ASSESSED", True, 2))
        self.assertEqual(found["peak"], {
            "calculated_bytes": FIXED + 2 * CONTEXT, "reserved_bytes": 2 * 512 * ROW, "stated_bytes": 500, "stated_accelerator_bytes": 700, "missing": 0,
        })
        # In the order of the plan: 5,000 ms with a retry, 2,000 ms, and the third waits for the second.
        self.assertEqual((found["queue"]["started"], found["queue"]["not_started"]), (3, 0))
        self.assertEqual(found["queue"]["delay_ms"], {"count": 3, "median": 0, "p95": 2000, "highest": 2000})

    def test_the_arm_without_a_model(self) -> None:
        found = self.look()[BASELINE]
        self.assertEqual((found["capacity"]["status"], found["queue"]["status"], found["peak"]["calculated_bytes"]), ("NOT_APPLICABLE", "NOT_APPLICABLE", None))
        self.assertEqual((found["starts"], found["cost_micros"]["charged"]), ({"cold": 0, "warm": 0, "unknown": 0}, 0))
        self.assertEqual(found["latency_ms"]["cold"], {"count": 0, "median": None, "p95": None})
        self.assertIsNone(found["output_tokens_per_1000_seconds"])

    def test_a_gap_is_no_zero(self) -> None:
        found = self.look()["beta"]
        self.assertEqual(found["review"]["seconds"], {"known": 0, "missing": 1})
        self.assertIsNone(found["review"]["seconds_per_answer"])
        self.assertIsNone(found["cost_micros"]["review_share_basis_points"])
        self.assertEqual(found["load_ms"]["count"], 0)

    def test_the_share_of_reviews(self) -> None:
        done = self.trials.replay([MEAN], {
            "alpha": {MEAN.id: [self.alpha.step(given=100, made=10)]}, "beta": {MEAN.id: [self.beta.step(given=10, made=1)]},
        }, {"alpha": {MEAN.id: Review(60, 40)}}, self.trials.plan([MEAN]))
        found = self.look(plan=self.trials.plan([MEAN]), done=done)
        self.assertEqual(found["alpha"]["cost_micros"]["review_share_basis_points"], 40 * 10_000 // 160)
        self.assertIsNone(found["beta"]["cost_micros"]["review_share_basis_points"])  # Nobody looked at its answer.


class Limits(ServiceCase):
    def test_an_unknown_layout(self) -> None:
        for changes, unknown in (({"cache": None}, ["cache"]), ({"build": None}, ["build"])):
            found = self.look(layouts={**self.layouts(), "alpha": layout(**{"build": self.plan["payload"]["arms"][0]["build"], **changes})})
            self.assertEqual((found["alpha"]["capacity"]["status"], found["alpha"]["capacity"]["unknown"]), ("UNASSESSED", unknown))
            self.assertEqual((found["alpha"]["queue"]["status"], found["alpha"]["queue"]["delay_ms"], found["alpha"]["capacity"]["fits"]), ("UNASSESSED", None, None))
            self.assertEqual(found["beta"]["queue"]["status"], "SIMULATED")
            # What the script said about the attempts is still counted.
            self.assertEqual(found["alpha"]["failures"]["retries"], 1)

    def test_an_expired_host(self) -> None:
        found = self.look(host(expires_at=T1))
        self.assertEqual({arm["queue"]["status"] for arm in found.values()}, {"NOT_APPLICABLE", "UNASSESSED"})

    def test_too_little_memory(self) -> None:
        room = {"ram_bytes": cell(1_000_000), "accelerator_bytes": cell(0)}
        need = FIXED + 2 * CONTEXT
        for spare, status in ((0, "SIMULATED"), (-1, "DOES_NOT_FIT")):
            found = self.look(host(accelerator_bytes=cell(need + spare), reserved=room, headroom_percent=0))["alpha"]
            self.assertEqual((found["queue"]["status"], found["capacity"]["short_bytes"]), (status, -spare))
        self.assertEqual((found["capacity"]["limited_by"], found["queue"]["started"], found["peak"]["calculated_bytes"]), ("accelerator", None, need))

    def test_shared_memory(self) -> None:
        found = self.look(unified())["alpha"]
        self.assertEqual((found["queue"]["status"], found["peak"]["reserved_bytes"]), ("SIMULATED", 2 * 512 * ROW))
        self.assertEqual(self.look(unified(ram_bytes=cell(3_500_000)))["alpha"]["capacity"]["limited_by"], "unified")

    def test_a_small_context_in_ram(self) -> None:
        none = {"ram_bytes": cell(1_000_000), "accelerator_bytes": cell(0)}
        parts = {"placement": "ram", "mapped_bytes": cell(0), "runtime_bytes": {"ram_bytes": cell(150_000), "accelerator_bytes": cell(0)}}
        found = self.look(host(accelerator_bytes=cell(0), reserved=none), self.layouts(**parts))["alpha"]
        self.assertEqual((found["queue"]["status"], found["peak"]["calculated_bytes"]), ("SIMULATED", 1_401_200 + 2 * CONTEXT))

    def test_a_full_queue(self) -> None:
        found = self.look(load=Load(1, 512, 1, 0))["alpha"]
        self.assertEqual((found["queue"]["started"], found["queue"]["not_started"]), (2, 1))

    def test_a_prompt_that_nobody_counted(self) -> None:
        """Beta has no script for two tasks, so its attempts were refused before a model was asked."""
        self.assertEqual(self.look()["beta"]["queue"]["started"], 1)
        done = self.trials.replay([MEAN], {"alpha": {MEAN.id: [self.alpha.step(answer=TimeoutError(), elapsed_ms=None)]}}, {}, self.trials.plan([MEAN]))
        found = self.look(plan=self.trials.plan([MEAN]), done=done)["alpha"]
        self.assertEqual(found["peak"]["reserved_bytes"], CONTEXT)

    def test_what_does_not_belong_together(self) -> None:
        self.refused("arm_missing", self.look, layouts={"alpha": self.layouts()["alpha"]})
        self.refused("plan_mismatch", self.look, layouts={**self.layouts(), "gamma": layout()})
        self.refused("layout_mismatch", self.look, layouts=self.layouts(build=digest("9")))
        self.refused("plan_mismatch", self.look, plan=self.trials.plan(TASKS, seed=8))
        self.refused("unknown_kind", self.look, layouts=self.layouts(), machine=layout())
        self.refused("attempts_incomplete", self.look, done=replace(self.done, attempts=self.done.attempts[1:]))
        for load_ in (Load(0, 512, 1, 0), Load(1, 0, 1, 0), Load(1, 1, -1, 0), Load(1, 1, 1, -1)):
            self.refused("invalid_load", self.look, load=load_)

    def test_everything_says_that_nothing_was_measured(self) -> None:
        self.look()
        body = load(canonical(self.record))["payload"]
        self.assertEqual((body["synthetic"], body["measured"], body["ranking"], body["eligible_for_promotion"]), (True, None, None, False))
        self.assertEqual(self.record["envelope"]["decision"]["outcome"], "NO_DECISION")
        for task in TASKS:
            self.assertNotIn(task.id.encode(), canonical(self.record))
        self.assertGreater(self.record["envelope"]["created_at"], T0)


class Same(ServiceCase):
    def test_the_same_bytes(self) -> None:
        first = self.look() and self.record
        self.look(layouts=dict(reversed(self.layouts().items())))
        self.assertEqual(canonical(first), canonical(self.record))

    def test_every_arm_gets_the_same_arrivals(self) -> None:
        """Both arms ask for the same answers in the same time, so they wait equally long."""
        steps = {name: {task.id: [world.step(given=100, made=10, elapsed_ms=1000)] for task in TASKS} for name, world in self.trials.worlds.items()}
        done = self.trials.replay(TASKS, steps, {}, self.plan)
        for gap in (0, 700):
            found = self.look(done=done, load=Load(1, 512, 4, gap))
            self.assertEqual(found["alpha"]["queue"], found["beta"]["queue"])
            self.assertEqual(found["alpha"]["queue"]["started"], 3)
            self.assertEqual(found["alpha"]["queue"]["delay_ms"]["highest"] == 2000, gap == 0)


if __name__ == "__main__":
    unittest.main()
