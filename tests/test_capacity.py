"""Memory by calculation, and a queue in front of it (#161). Every host, build and time is invented."""

import random
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

from capacity_support import MIXED, RULES, SMALL, UNKNOWN, arrivals, cache, cell, host, layout, mixed, report, unified
from fzkml_common import canonical, load
from observability import Job, Reservations, Rules, feasible, request_bytes, simulate
from observability.capacity import cache_bytes, plan_capacity
from support import ContractTest, copy, reseal
from trust_support import LATER, T1

SEQUENCE = 524_288  # 2 layers x 2 (keys, values) x 4 heads x 8 numbers x 2 bytes x 2048 tokens.


def row(record: Any, context: int = 2048, sequences: int = 1, batch: int = 512) -> dict[str, Any]:
    found: dict[str, Any] = next(
        item for item in record["payload"]["builds"][0]["combinations"]
        if (item["context_tokens"], item["sequences"], item["batch_tokens"]) == (context, sequences, batch)
    )
    return found


class ByHand(ContractTest):
    """The numbers here were worked out by hand from the layout, not copied from a report."""

    def test_separate_memory(self) -> None:
        record = load(canonical(report(host())))
        body = record["payload"]
        self.assertEqual(body["usable"], {"ram_bytes": 8_000_000, "accelerator_bytes": 3_500_000})
        self.assertEqual((body["authorizes_run"], record["envelope"]["decision"]["outcome"]), (False, "NO_DECISION"))
        # 1,000,000 weights, 100,000 runtime and 512 x 100 activations. In RAM 50,000 + 200,000 and the mapped weights.
        four = row(record, sequences=4)
        self.assertEqual((four["accelerator_bytes"], four["ram_bytes"]), (1_151_200 + 4 * SEQUENCE, 1_250_000))
        self.assertEqual((four["feasible"], four["limited_by"], four["spare_bytes"], four["short_bytes"]), (True, None, 251_648, 0))
        eight = row(record, sequences=8)
        self.assertEqual((eight["feasible"], eight["limited_by"], eight["short_bytes"], eight["spare_bytes"]), (False, "accelerator", 1_845_504, 0))
        most = {(item["context_tokens"], item["batch_tokens"]): item["sequences"] for item in body["builds"][0]["most_sequences"]}
        self.assertEqual(most, {(2048, 512): 4, (2048, 2048): 4, (8192, 512): 1, (8192, 2048): 1, (32768, 512): 0, (32768, 2048): 0})
        self.assertEqual(len(body["builds"][0]["combinations"]), 24)

    def test_unified_memory_counts_shared_pages_once(self) -> None:
        # One attention layer keeps 1024 tokens of 34 bytes twice, 69,632. Three state layers add 30,000.
        found = row(report(unified(), mixed()))
        self.assertEqual((found["accelerator_bytes"], found["ram_bytes"]), (1_151_200 + 99_632, 250_000))
        self.assertEqual(found["spare_bytes"], 5_400_000 - 1_250_832)
        # With less shared memory the sum decides, although each part would fit.
        tight = row(report(unified(ram_bytes=cell(2_700_000)), mixed()))
        self.assertEqual((tight["limited_by"], tight["short_bytes"]), ("unified", 1_500_832 - 1_430_000))
        separate = row(report(host(ram_bytes=cell(2_700_000)), mixed()))
        self.assertTrue(separate["feasible"])
        self.assertEqual(separate["ram_bytes"], 1_250_000)

    def test_only_ram(self) -> None:
        build = layout(placement="ram", mapped_bytes=cell(0), runtime_bytes={"ram_bytes": cell(150_000), "accelerator_bytes": cell(0)})
        none = {"ram_bytes": cell(1_000_000), "accelerator_bytes": cell(0)}
        found = row(report(host(accelerator_bytes=cell(0), reserved=none), build))
        self.assertEqual((found["ram_bytes"], found["accelerator_bytes"], found["feasible"]), (1_401_200 + SEQUENCE, 0, True))


class Edges(ContractTest):
    def test_exact_fit_and_one_byte_more(self) -> None:
        exact = 1_151_200 + 2 * SEQUENCE
        room = {"ram_bytes": cell(1_000_000), "accelerator_bytes": cell(0)}
        for spare, fits, most in ((0, True, 2), (-1, False, 1)):
            machine = host(accelerator_bytes=cell(exact + spare), reserved=room, headroom_percent=0)
            found = report(machine)
            self.assertEqual((row(found, sequences=2)["feasible"], row(found, sequences=2)["short_bytes"]), (fits, -spare))
            self.assertEqual(found["payload"]["builds"][0]["most_sequences"][0]["sequences"], most)

    def test_no_capacity(self) -> None:
        found = report(host(accelerator_bytes=cell(0)))
        self.assertEqual(found["payload"]["usable"]["accelerator_bytes"], 0)
        self.assertFalse(any(item["feasible"] for item in found["payload"]["builds"][0]["combinations"]))
        self.assertEqual({item["sequences"] for item in found["payload"]["builds"][0]["most_sequences"]}, {0})

    def test_ram_can_be_the_limit_of_a_build_on_an_accelerator(self) -> None:
        found = report(host(ram_bytes=cell(2_000_000)))
        self.assertEqual(row(found)["limited_by"], "ram")
        self.assertEqual({item["sequences"] for item in found["payload"]["builds"][0]["most_sequences"]}, {0})

    def test_context_and_batch(self) -> None:
        found = report(host(), layout(context_tokens=2048), batches=(4, 512))
        self.assertEqual(row(found, context=8192)["limited_by"], "context")
        self.assertEqual(row(found, sequences=8, batch=4)["limited_by"], "batch")
        self.assertEqual(found["payload"]["builds"][0]["most_sequences"][-1]["sequences"], 0)
        roomy = report(host(accelerator_bytes=cell(90_000_000)), batches=(4,))
        self.assertEqual(roomy["payload"]["builds"][0]["most_sequences"][0]["sequences"], 4)

    def test_blocks_are_held_whole(self) -> None:
        said = layout()["payload"]["cache"]
        self.assertEqual((cache_bytes(said, 1), cache_bytes(said, 256), cache_bytes(said, 257)), (65_536, 65_536, 131_072))
        self.assertEqual(cache_bytes(cache({**SMALL, "head_dim": 9}, elements=32, size=34), 256), 2 * 2 * 256 * 2 * 34)
        self.assertEqual(request_bytes(layout(), 200, 57), 131_072)
        self.refused("context_exceeded", request_bytes, layout(), 32_768, 1)
        self.refused("context_exceeded", request_bytes, layout(), 5, 0)
        self.refused("invalid_tokens", cache_bytes, said, 0)

    def test_more_never_needs_less(self) -> None:
        rng = random.Random(3)
        for _ in range(20):
            step, window = rng.choice((1, 64, 256)), rng.choice((None, 3000))
            build = layout(cache=cache({**SMALL, "layers": rng.randint(1, 9), "window": window}, step=step))
            found = report(host(accelerator_bytes=cell(rng.randint(0, 9_000_000))), build, contexts=(1000, 2048, 5000), batches=(16, 512))
            table = {(item["context_tokens"], item["sequences"], item["batch_tokens"]): item for item in found["payload"]["builds"][0]["combinations"]}
            for one, small in table.items():
                for other, big in table.items():
                    if all(low <= high for low, high in zip(one, other, strict=True)):
                        self.assertLessEqual(small["accelerator_bytes"], big["accelerator_bytes"])
                        self.assertTrue(small["feasible"] or not big["feasible"])
            for item in found["payload"]["builds"][0]["most_sequences"]:
                for number in (1, 2, 4, 8):
                    fits = table[item["context_tokens"], number, item["batch_tokens"]]["feasible"]
                    self.assertEqual(fits, number <= item["sequences"])


class Unknown(ContractTest):
    def unassessed(self, record: Any, *fields: str) -> None:
        (build,) = record["payload"]["builds"]
        self.assertEqual((build["status"], build["unknown"], build["combinations"], build["most_sequences"]), ("UNASSESSED", sorted(fields), [], []))
        self.refused("capacity_unassessed", feasible, record, build["layout"], context_tokens=2048, sequences=1, batch_tokens=512)

    def test_each_unknown_part_of_a_build(self) -> None:
        for name in ("build", "runtime", "precision", "placement", "context_tokens", "cache"):
            self.unassessed(report(host(), layout(**{name: None})), name)
        for name in ("weights_bytes", "mapped_bytes", "activation_bytes_per_token"):
            self.unassessed(report(host(), layout(**{name: UNKNOWN})), name)
        self.unassessed(report(host(), layout(runtime_bytes={"ram_bytes": UNKNOWN, "accelerator_bytes": cell(0)})), "runtime_bytes/ram_bytes")

    def test_an_unknown_architecture(self) -> None:
        for name in ("layers", "kv_heads", "head_dim"):
            self.unassessed(report(host(), layout(cache=cache({**SMALL, name: None}))), f"cache/groups/0/{name}")
        self.unassessed(report(host(), layout(cache=cache({**SMALL, "window_known": False}))), "cache/groups/0/window")
        self.unassessed(report(host(), layout(cache=cache(SMALL, {**MIXED[1], "bytes_per_sequence": UNKNOWN}))), "cache/groups/1/bytes_per_sequence")
        self.refused("layout_unknown", request_bytes, layout(cache=None), 1, 1)

    def test_an_unknown_or_old_host(self) -> None:
        self.unassessed(report(host(ram_bytes=UNKNOWN)), "host/ram_bytes")
        for now in (LATER, "2029-01-01T00:00:00Z"):
            found = report(host(), now=now)
            self.unassessed(found, "host/stale")
            self.assertIsNone(found["payload"]["usable"])

    def test_one_unknown_build_does_not_hide_another(self) -> None:
        found = report(host(), layout(), layout(precision=None))
        self.assertEqual(sorted(item["status"] for item in found["payload"]["builds"]), ["ASSESSED", "UNASSESSED"])

    def test_assumptions_are_named(self) -> None:
        build = layout(weights_bytes=cell(1_000_000, "measured"), mapped_bytes=cell(1_000_000, "stated"))
        assumed = report(host(ram_bytes=cell(10_000_000, "measured")), build)["payload"]["builds"][0]["assumed"]
        self.assertIn("mapped_bytes", assumed)
        self.assertIn("host/accelerator_bytes", assumed)
        self.assertFalse({"weights_bytes", "host/ram_bytes"} & set(assumed))

    def test_contradictions_are_refused(self) -> None:
        for wrong in ({"value": None, "basis": "estimated"}, {"value": 0, "basis": "missing"}):
            self.refused("contradictory_cell", layout, weights_bytes=wrong)
            self.refused("contradictory_cell", host, ram_bytes=wrong)
            broken = copy(host())
            broken["payload"]["ram_bytes"] = wrong
            self.refused("contradictory_cell", report, reseal(broken))
        self.refused("contradictory_layout", layout, placement="ram")
        empty = {**MIXED[1], "bytes_per_sequence": cell(0)}
        self.refused("contradictory_layout", report, host(), layout(cache=cache(empty)))
        self.refused("schema_violation", layout, precision="tiny")
        self.refused("schema_violation", layout, weights_bytes=cell(-1))
        self.refused("unknown_kind", report, layout())
        self.refused("unknown_kind", report, host(), host())
        for options in ({"contexts": ()}, {"sequences": (0,)}, {"batches": (512, 512)}):
            self.refused("invalid_sweep", report, host(), **options)
        self.refused("invalid_sweep", report, host(), layout(), layout())
        self.refused("invalid_sweep", plan_capacity, host(), [], now=T1, policy_epoch=0)

    def test_looking_up_a_combination(self) -> None:
        build, found = layout(), report(host())
        name = build["envelope"]["digest"]
        self.assertTrue(feasible(found, name, context_tokens=2048, sequences=4, batch_tokens=512)["feasible"])
        self.refused("capacity_exceeded", feasible, found, name, context_tokens=2048, sequences=8, batch_tokens=512)
        self.refused("capacity_unassessed", feasible, found, name, context_tokens=2049, sequences=1, batch_tokens=512)
        self.refused("capacity_unassessed", feasible, found, "sha256:" + "0" * 64, context_tokens=2048, sequences=1, batch_tokens=512)
        self.refused("unknown_kind", feasible, build, name, context_tokens=2048, sequences=1, batch_tokens=512)

    def test_the_order_of_builds_changes_nothing(self) -> None:
        one, two = layout(), mixed()
        self.assertEqual(canonical(report(host(), one, two)), canonical(report(host(), two, one)))


class Promises(ContractTest):
    def test_each_is_given_back_once(self) -> None:
        memory = Reservations(10)
        memory.reserve(1, 6)
        self.refused("capacity_exceeded", memory.reserve, 2, 5)
        memory.reserve(2, 4)
        self.refused("already_reserved", memory.reserve, 1, 1)
        memory.release(1)
        self.refused("already_settled", memory.release, 1)
        self.refused("already_reserved", memory.reserve, 1, 1)
        self.refused("unknown_reservation", memory.release, 3)
        for amount in (0, -1, True):
            self.refused("invalid_amount", memory.reserve, 4, amount)
        self.assertEqual((memory.outstanding, memory.peak, memory.reserved, memory.released), (4, 10, 2, 1))
        for limit in (-1, None):
            self.refused("invalid_limit", Reservations, limit)


class Queue(ContractTest):
    def go(self, *jobs: Job, **rules: int) -> dict[str, Any]:
        said = Rules(**{"limit_bytes": 10, "most_running": 2, "most_waiting": 2, **rules})
        body: dict[str, Any] = load(canonical(simulate(jobs, said, now=T1, policy_epoch=0)))["payload"]
        self.assertEqual(sum(body["outcomes"].values()), len(jobs))
        return body

    def ended(self, body: dict[str, Any]) -> dict[str, int]:
        return {name: count for name, count in body["outcomes"].items() if count}

    def test_by_hand(self) -> None:
        job = Job(0, 6, 100, 1000, 1000)
        # The second waits for the first, 90 ms. The third would fit beside the first, but does not overtake.
        body = self.go(job, replace(job, arrives=10), replace(job, arrives=20, amount=4))
        self.assertEqual(body["queue_delay_ms"], {"count": 3, "median": 80, "p95": 90, "highest": 90})
        self.assertEqual(body["peak"], {"outstanding_bytes": 10, "running": 2, "waiting": 2})
        self.assertEqual((body["reserved"], body["released"], self.ended(body)), (3, 3, {"completed": 3}))
        self.assertIsNone(body["model_throughput"])

    def test_every_ending(self) -> None:
        job = Job(0, 10, 100, 1000, 1000)
        later = replace(job, arrives=10)
        self.assertEqual(self.ended(self.go(job, replace(later, waits=50))), {"completed": 1, "deadline_expired": 1})
        self.assertEqual(self.ended(self.go(job, replace(later, cancelled=50))), {"completed": 1, "cancelled_waiting": 1})
        self.assertEqual(self.ended(self.go(replace(job, cancelled=50))), {"cancelled_running": 1})
        self.assertEqual(self.ended(self.go(replace(job, lease=99))), {"lease_expired": 1})
        self.assertEqual(self.ended(self.go(replace(job, lease=100))), {"completed": 1})
        self.assertEqual(self.ended(self.go(replace(job, amount=11))), {"too_large": 1})
        self.assertEqual(self.ended(self.go(job, most_running=0)), {"too_large": 1})
        self.assertEqual(self.ended(self.go(job, later, later, later)), {"completed": 3, "queue_full": 1})
        self.assertEqual(self.ended(self.go(job, limit_bytes=0)), {"too_large": 1})
        self.assertEqual(self.ended(self.go(job, later, most_waiting=0)), {"completed": 1, "queue_full": 1})

    def test_memory_comes_back_when_work_stops_early(self) -> None:
        job = Job(0, 10, 1000, 5000, 5000)
        for early in (replace(job, cancelled=50), replace(job, lease=50)):
            body = self.go(early, replace(job, arrives=1))
            self.assertEqual((body["queue_delay_ms"]["highest"], body["peak"]["outstanding_bytes"]), (49, 10))

    def test_giving_up_lets_the_next_one_start(self) -> None:
        job = Job(0, 6, 1000, 5000, 5000)
        body = self.go(job, replace(job, arrives=1, waits=50), replace(job, arrives=2, amount=4))
        self.assertEqual((body["queue_delay_ms"]["highest"], body["gave_up_after_ms"]["highest"]), (49, 50))

    def test_one_moment(self) -> None:
        """Memory given back at the deadline still counts, and all of it is back before anyone starts."""
        job = Job(0, 5, 100, 1000, 1000)
        body = self.go(job, job, replace(job, arrives=50, amount=10, waits=50))
        self.assertEqual((self.ended(body), body["queue_delay_ms"]["highest"]), ({"completed": 3}, 50))
        # 5 and 4 end together. The 6 that waits starts beside neither, so the peak stays 9.
        body = self.go(job, replace(job, amount=4), replace(job, arrives=50, amount=6))
        self.assertEqual((body["peak"]["outstanding_bytes"], body["peak"]["running"]), (9, 2))

    def test_nothing_arrives(self) -> None:
        self.assertEqual(self.go()["queue_delay_ms"], {"count": 0, "median": None, "p95": None, "highest": None})

    def test_invalid_jobs(self) -> None:
        job = Job(0, 1, 1, 1, 1)
        for wrong in (replace(job, amount=0), replace(job, arrives=-1), replace(job, cancelled=-1), replace(job, takes=1.5), replace(job, lease=True)):
            self.refused("invalid_job", self.go, wrong)
        self.refused("invalid_job", self.go, job, most_running=-1)

    def test_ten_thousand_arrivals(self) -> None:
        """An outside check of the whole run: memory is never overdrawn, and every promise comes back."""
        jobs, seen = arrivals(10_000), []

        class Watched(Reservations):
            def reserve(self, key: int, amount: int) -> None:
                super().reserve(key, amount)
                seen.append(self.outstanding)

            def release(self, key: int) -> None:
                super().release(key)
                seen.append(self.outstanding)

        with mock.patch("observability.admission.Reservations", Watched):
            record = simulate(jobs, RULES, now=T1, policy_epoch=0)
        body = record["payload"]
        self.assertEqual((sum(body["outcomes"].values()), len(seen)), (10_000, 2 * body["started"]))
        self.assertTrue(all(0 <= amount <= RULES.limit_bytes for amount in seen))
        self.assertEqual((seen[-1], max(seen), body["left_outstanding_bytes"]), (0, body["peak"]["outstanding_bytes"], 0))
        self.assertTrue(all(body["outcomes"].values()), body["outcomes"])
        self.assertLessEqual(body["peak"]["waiting"], RULES.most_waiting)
        self.assertLessEqual(body["peak"]["running"], RULES.most_running)
        self.assertEqual(canonical(record), canonical(simulate(arrivals(10_000), RULES, now=T1, policy_epoch=0)))


if __name__ == "__main__":
    unittest.main()
