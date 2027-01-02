"""Hand-calculated schedules and invariants at the offline replay boundary."""

import random
from dataclasses import replace
from unittest import TestCase

from capacity_support import host
from fzkml_common import ContractError, canonical, load
from test_trial_service import ServiceCase
from trial_replay import Load, deadline_service
from trial_replay.benchmark_deadlines import check_trace
from trial_replay.deadlines import Attempt, Limits, Request, Schedule, simulate_deadlines
from trial_support import SECRET
from trust_support import T1


def job(at=0, takes=80, **changes):
    return replace(Request(at, 1, 100, 100, 120, (Attempt(takes),)), **changes)


class DeadlineTest(TestCase):
    def test_arrival_relative_cap_and_exact_tie(self):
        requests = [job(0), job(1)]
        soft = simulate_deadlines(requests, Limits(1, 1, 1, 1))
        self.assertEqual([(r.status, r.finished_ms, r.queue_ms) for r in soft.outcomes],
                         [("on_time", 80, 0), ("late", 160, 79)])
        hard = simulate_deadlines(requests, Limits(1, 1, 1, 1), Schedule(hard_deadline=True))
        self.assertEqual([(r.status, r.finished_ms, r.service_ms) for r in hard.outcomes],
                         [("on_time", 80, 80), ("expired", 101, 21)])
        tied = simulate_deadlines([job(takes=100, lease_ms=100, cancel_ms=100)], Limits(1, 1, 0, 1))
        self.assertEqual(tied.outcomes[0].status, "on_time")

    def test_cancellation_precedes_dispatch_and_zero_wait_is_immediate_only(self):
        result = simulate_deadlines([job(takes=20), job(cancel_ms=20), job(at=20, takes=1, wait_ms=0)],
                                    Limits(1, 1, 1, 1))
        self.assertEqual([r.status for r in result.outcomes], ["on_time", "cancelled", "on_time"])
        tied = [e.kind for e in result.events if e.time_ms == 20]
        self.assertEqual(tied, ["finish", "release", "terminal", "cancel", "terminal", "arrival", "start"])
        queue = simulate_deadlines([job(), job(wait_ms=0), job(cancel_ms=0)], Limits(1, 1, 1, 1))
        self.assertEqual([r.reason for r in queue.outcomes], ["completed", "queue_timeout", "cancelled"])

    def test_retries_unknown_service_and_reconciled_leases(self):
        requests = [
            job(attempts=(Attempt(80, False), Attempt(8)), lease_ms=20, retry_ms=7),
            job(at=102, attempts=(Attempt(5, False), Attempt(3, False)), retry_ms=2),
            job(at=120, attempts=(Attempt(None),)), job(at=121, attempts=()),
        ]
        result = simulate_deadlines(requests, Limits(1, 1, 1, 1))
        self.assertEqual([(r.status, r.finished_ms, r.starts, r.service_ms) for r in result.outcomes],
                         [("on_time", 35, 2, 28), ("failed", 112, 2, 8), ("unknown", 120, 0, 0),
                          ("never_started", 121, 0, 0)])
        self.assertEqual((result.payload["retries"], result.payload["reserved"], result.payload["released"]), (2, 4, 4))
        with self.assertRaisesRegex(ContractError, "invalid_job"):
            simulate_deadlines([job(takes=-1)], Limits(1, 1, 0, 1))

    def test_contention_and_bounded_batch_collection(self):
        jobs = [job(takes=10), job(at=4, takes=10)]
        plain = simulate_deadlines(jobs, Limits(2, 2, 2, 2))
        contended = simulate_deadlines(jobs, Limits(2, 2, 2, 2), Schedule(rates_per_mille=(1000, 500)))
        self.assertEqual([r.finished_ms for r in plain.outcomes], [10, 14])
        self.assertEqual([r.finished_ms for r in contended.outcomes], [16, 20])
        batch = simulate_deadlines(jobs, Limits(2, 2, 2, 2), Schedule(batch_window_ms=5))
        self.assertEqual([r.finished_ms for r in batch.outcomes], [14, 14])
        tokens = simulate_deadlines([job(takes=10, batch_tokens=2), job(takes=10)], Limits(2, 2, 2, 2))
        self.assertEqual(tokens.outcomes[1].queue_ms, 10)
        self.assertEqual(tokens.payload["peak"]["batch_tokens"], 2)

    def test_head_of_line_backpressure_and_priority(self):
        jobs = [job(takes=20), job(at=1, takes=10, reserved_bytes=2),
                job(at=2, takes=2, deadline_ms=10, priority=1)]
        for order, expected in (("fifo", "expired"), ("deadline", "on_time"), ("priority", "on_time")):
            result = simulate_deadlines(jobs, Limits(2, 2, 2, 2), Schedule(order=order))
            self.assertEqual(result.outcomes[2].status, expected)
        fifo = simulate_deadlines(jobs, Limits(2, 2, 2, 2))
        self.assertEqual(fifo.payload["head_of_line_ms"], 10)
        burst = simulate_deadlines([job() for _ in range(10)], Limits(2, 2, 1, 2))
        self.assertEqual(burst.payload["outcomes"]["refused"], 7)
        self.assertEqual(burst.payload["peak"]["waiting"], 1)

    def test_seeded_replay_stays_within_each_resource(self):
        rng = random.Random(240)
        jobs = [job(at=i//3, takes=rng.randrange(1, 50), reserved_bytes=rng.randrange(1, 6),
                    cancel_ms=rng.choice((None, None, 17)), priority=rng.randrange(3), batch_tokens=rng.randrange(1, 4))
                for i in range(250)]
        for slots in (1, 2, 4, 8):
            limit, policy = Limits(slots * 4, slots, 10, slots * 2), Schedule(hard_deadline=True, rates_per_mille=(1000, 800))
            result = simulate_deadlines(jobs, limit, policy)
            self.assertEqual(result, simulate_deadlines(jobs, limit, policy))
            self.assertEqual(len(result.outcomes), len(jobs))
            self.assertEqual(result.payload["reserved"], result.payload["released"])
            self.assertLessEqual(result.payload["peak"]["waiting"], limit.waiting)
            self.assertLessEqual(result.payload["peak"]["reserved_bytes"], limit.reserved_bytes)
            self.assertFalse(any(row.status == "on_time" and row.finished_ms > j.arrives + j.deadline_ms
                                 for row, j in zip(result.outcomes, jobs, strict=True)))
            check_trace(result, len(jobs))

    def test_trace_detects_an_unbalanced_or_duplicate_event(self):
        result = simulate_deadlines([job()], Limits(1, 1, 1, 1))
        for kind in ("terminal", "start", "release"):
            index = next(i for i, event in enumerate(result.events) if event.kind == kind)
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(RuntimeError, "trace does not reconcile"):
                    check_trace(replace(result, events=result.events + (result.events[index],)), 1)
                with self.assertRaisesRegex(RuntimeError, "trace does not reconcile"):
                    check_trace(replace(result, events=result.events[:index] + result.events[index + 1:]), 1)


class IntegrationTest(ServiceCase):
    def test_trial_links_scripted_attempts_to_total_deadlines(self):
        args = (self.plan, self.done, self.layouts(), host(), Load(1, 512, 4, 0))
        result = deadline_service(*args, now=T1, run_secret=SECRET, lease_ms=10_000)
        payload = load(canonical(result))["payload"]
        self.assertEqual(payload["measured"], None)
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        arms = {arm["id"]: arm for arm in payload["arms"]}
        self.assertEqual(arms["alpha"]["simulation"]["arrived"], 3)
        self.assertEqual(arms["alpha"]["simulation"]["retries"], 1)
        self.assertEqual(arms["beta"]["simulation"]["outcomes"]["never_started"], 2)
        self.assertEqual(canonical(result), canonical(deadline_service(*args, now=T1, run_secret=SECRET, lease_ms=10_000)))
        self.refused("attempts_incomplete", deadline_service, self.plan, self.done,
                     self.layouts(), host(), Load(1, 512, 4, 0), now=T1, run_secret=b"wrong".ljust(32, b"-"))
