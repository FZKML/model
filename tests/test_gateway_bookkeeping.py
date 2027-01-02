"""Refuse contradictory budget evidence without freeing a tracked executor."""

from unittest.mock import patch

from gateway.attempts import Books
from test_gateway_recovery import RecoveryCase, T1


class Bookkeeping(RecoveryCase):
    def completed(self):
        world = self.world
        request, decision = world.ready()
        # Simulate the gap after the attempt record commits and before either downstream update.
        with patch.object(Books, "close"):
            outcome = world.go(request, decision)
        self.assertEqual(outcome.state, "COMPLETED")
        return world.recovery(), outcome.attempt, decision["envelope"]["digest"]

    def test_missing_budget_evidence_keeps_executor_until_exact_hold_returns(self):
        recovery, attempt, decision = self.completed()
        name = attempt["envelope"]["subject"]["id"]
        with patch.object(Books, "hold", return_value=None):
            recovered = recovery.recover(T1)
        self.assertEqual(recovered.failed, {name: "unknown_reservation"})
        self.assertTrue(self.world.broker.unsettled(decision))
        self.assertEqual(self.held()["state"], "OPEN")
        self.assertEqual(recovery.recover(T1).failed, {})
        self.assertFalse(self.world.broker.unsettled(decision))
        self.assertEqual(self.held()["state"], "SETTLED")
        before = self.world.dump()
        self.assertEqual(recovery.recover(T1).failed, {})
        self.assertEqual(self.world.dump(), before)
        self.assertEqual(self.world.contacts(), ["count", "complete"])

    def test_conflicting_reservation_cannot_release_broker_or_charge_budget(self):
        world = self.world
        reserve = world.budget.admit

        def different_hold(run, number, ceiling, now):
            return reserve(run, number, ceiling - 1, now)

        with patch.object(world.budget, "admit", side_effect=different_hold):
            recovery, attempt, decision = self.completed()
        name = attempt["envelope"]["subject"]["id"]
        journal = world.dump()
        for _ in range(2):
            self.assertEqual(recovery.recover(T1).failed, {name: "conflicting_settlement"})
            self.assertTrue(world.broker.unsettled(decision))
            self.assertEqual(self.held()["state"], "OPEN")
            self.assertEqual(world.dump(), journal)
