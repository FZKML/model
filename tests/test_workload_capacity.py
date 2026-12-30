"""Pressure and invalid-configuration regressions for offline admission estimates."""

import unittest
from dataclasses import replace

from capacity_support import UNKNOWN, cell, host, layout, unified
from fzkml_common import ContractError
from observability import RuntimeLimits, Throughput, TokenBudget, WorkloadLimits, plan_capacity, plan_workload, request_bytes
from trust_support import LATER, T0, T1


class WorkloadCapacityTests(unittest.TestCase):
    def setUp(self):
        self.machine, self.build = host(), layout()
        self.limits, self.job = WorkloadLimits(512, 2, 1), TokenBudget(256, 256)

    def plan(self, **changes):
        return plan_workload(**{
            "host": self.machine, "layout": self.build, "limits": self.limits,
            "request": self.job, "now": T1, "policy_epoch": 0, **changes,
        })

    def test_exact_reservations_in_both_pools(self):
        first = self.plan()
        second = self.plan(active=(TokenBudget(256, 1),))
        self.assertEqual(first["status"], "FITS")
        self.assertFalse(first["authorizes_run"])
        self.assertEqual(first["required_bytes"]["ram"], 1_250_000)
        self.assertEqual(second["required_bytes"]["ram"], 1_250_000)
        self.assertEqual(second["required_bytes"]["accelerator"] - first["required_bytes"]["accelerator"], 131_072)

    def test_fifo_waiting_running_and_queue_limit(self):
        self.assertEqual(self.plan(waiting=1)["reasons"], ["queue_full"])
        self.assertEqual(self.plan(active=(self.job, self.job))["status"], "QUEUE")
        self.assertEqual(self.plan(active=(self.job, self.job), service_budget_ms=500)["status"], "UNASSESSED")
        self.assertEqual(self.plan(limits=WorkloadLimits(512, 2, 2), waiting=1)["status"], "QUEUE")

    def test_memory_pressure_and_context(self):
        self.assertEqual(self.plan(request=TokenBudget(16_384, 256))["reasons"], ["accelerator_capacity_exceeded"])
        self.assertEqual(self.plan(request=TokenBudget(32_768, 1))["reasons"], ["context_exceeded"])
        self.assertEqual(self.plan(host=unified(ram_bytes=cell(2_000_000)))["reasons"], ["unified_capacity_exceeded"])
        self.assertEqual(self.plan(active=(TokenBudget(8192, 1),), request=TokenBudget(8192, 1))["status"], "QUEUE")

    def test_unmeasured_or_stale_host(self):
        for options in ({"host": host(ram_bytes=UNKNOWN)}, {"host": host(synthetic=False)}, {"now": LATER}, {"policy_epoch": 1}):
            with self.subTest(options=tuple(options)):
                self.assertEqual(self.plan(**options)["status"], "UNASSESSED")

    def test_throughput_must_match_exact_workload_and_stay_current(self):
        rate = Throughput(
            self.machine["envelope"]["digest"], self.build["envelope"]["digest"], 512, 1, 512, 256, T0, LATER,
        )
        self.assertEqual(self.plan(service_budget_ms=1500, throughput=rate)["estimated_service_ms"], 1500)
        self.assertEqual(self.plan(service_budget_ms=1499, throughput=rate)["reasons"], ["service_budget_exceeded"])
        self.assertEqual(self.plan(service_budget_ms=2000)["reasons"], ["throughput_missing"])
        for measurement in (replace(rate, running=2), replace(rate, expires_at=T1), replace(rate, batch_tokens=1024),
                            replace(rate, host_digest=rate.layout_digest), replace(rate, layout_digest=rate.host_digest)):
            self.assertEqual(self.plan(service_budget_ms=2000, throughput=measurement)["status"], "UNASSESSED")

    def test_invalid_configuration(self):
        for options in (
            {"request": TokenBudget(True, 1)}, {"request": TokenBudget(1, -1)},
            {"waiting": -1}, {"limits": WorkloadLimits(1, 2, 1)}, {"service_budget_ms": True},
            {"active": (TokenBudget(32_768, 1),)}, {"active": (TokenBudget(16_384, 8192),)},
        ):
            with self.subTest(options=options), self.assertRaises(ContractError):
                self.plan(**options)
        with self.assertRaisesRegex(ContractError, "invalid_tokens"):
            request_bytes(self.build, True, 2)

    def test_explicit_runtime_limits_constrain_individual_and_combined_requests(self):
        runtime = RuntimeLimits(self.machine["envelope"]["digest"], self.build["envelope"]["digest"], T0, LATER,
                                256, 256, 512, 512, 2, startup_ms=50)
        self.assertEqual(self.plan(runtime=runtime)["status"], "FITS")
        for changes, reason in (
            ({"request": TokenBudget(257, 256)}, "runtime_prompt_exceeded"),
            ({"limits": WorkloadLimits(513, 2, 1)}, "runtime_batch_exceeded"),
            ({"limits": WorkloadLimits(512, 3, 1)}, "runtime_sequences_exceeded"),
        ):
            self.assertIn(reason, self.plan(runtime=runtime, **changes)["reasons"])
        for invalid in (replace(runtime, max_context_tokens=None), replace(runtime, expires_at=T1),
                        replace(runtime, layout_digest=runtime.host_digest)):
            self.assertEqual(self.plan(runtime=invalid)["status"], "UNASSESSED")
        with self.assertRaisesRegex(ContractError, "invalid_active_reservation"):
            self.plan(runtime=runtime, active=(TokenBudget(257, 1),))

    def test_total_budget_counts_elapsed_time_startup_and_exact_token_shape(self):
        host_id, layout_id = self.machine["envelope"]["digest"], self.build["envelope"]["digest"]
        rate = Throughput(host_id, layout_id, 512, 1, 512, 256, T0, LATER, workload=(self.job,))
        runtime = RuntimeLimits(host_id, layout_id, T0, LATER, 512, 512, 1024, 512, 2, startup_ms=50)
        settings = {"runtime": runtime, "throughput": rate, "elapsed_ms": 450}
        self.assertEqual(self.plan(total_budget_ms=2000, **settings)["estimated_service_ms"], 1550)
        self.assertEqual(self.plan(total_budget_ms=1999, **settings)["reasons"], ["total_deadline_exceeded"])
        self.assertEqual(self.plan(total_budget_ms=450, **settings)["reasons"], ["total_deadline_exhausted"])
        self.assertEqual(self.plan(request=TokenBudget(255, 257), total_budget_ms=2000, **settings)["status"], "UNASSESSED")

    def test_non_synthetic_host_cannot_use_an_estimated_memory_cell_or_layout(self):
        build = layout(synthetic=False)
        real = host(synthetic=False, ram_bytes=cell(10_000_000, "measured"), accelerator_bytes=cell(4_000_000, "measured"))
        for machine, model, expected in ((host(synthetic=False), build, "UNASSESSED"),
                                         (real, self.build, "UNASSESSED"), (real, build, "ASSESSED")):
            report = plan_capacity(machine, [model], now=T1, policy_epoch=0)["payload"]["builds"][0]
            self.assertEqual(report["status"], expected)
        self.assertEqual(self.plan(host=real, layout=build)["reasons"], ["runtime_limits_missing"])
