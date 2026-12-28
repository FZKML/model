"""Who may write where, whatever happens in between (#20)."""

import random
import unittest
from datetime import timedelta
from typing import Any

from broker import Decision, overlap
from broker_support import NOTHING, BrokerWorld
from fzkml_common import ContractError, Ledger, parse_time
from support import ContractTest
from trust_support import T1

END, AFTER = "2030-01-01T00:04:00Z", "2030-01-01T00:10:00Z"


def acquire(world: BrokerWorld, who: str, now: str, **changes: Any) -> Decision:
    """A write lease asked for at ``now``, with a capability that is valid then."""
    proposal = world.proposal(who, **{"write": True, "expires_at": later(now, 300), **changes})
    crossing = world.crossing(who, proposal, not_before=now, expires_at=later(now, 240))
    return world.broker.acquire(proposal, *crossing, now)


def later(now: str, seconds: int) -> str:
    return (parse_time(now) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Unresolved(ContractTest):
    """An executor that nobody has seen stop keeps its paths."""

    def setUp(self) -> None:
        self.world = BrokerWorld()
        self.addCleanup(self.world.close)
        self.broker = self.world.broker
        self.lease = self.world.lease(write=True, expires_at=END)

    def confirm(self, who: str = "security", now: str = T1, version: str = "1.1.0") -> None:
        self.world.end(self.lease, who, "confirm_stopped", now, schema_version=version)

    def test_expiry_does_not_free_the_paths(self) -> None:
        decision = self.world.start(self.lease)
        for now in (END, AFTER):
            self.assertEqual(acquire(self.world, "second", now).reason, "writer_draining")
        self.assertTrue(acquire(self.world, "second", AFTER, paths=["docs"]).allowed)
        self.assertTrue(acquire(self.world, "second", AFTER, write=False).allowed)
        self.assertEqual(self.broker.unfinished("propose_patch"), [decision])
        self.assertEqual(self.broker.unfinished("run_worker"), [])
        self.broker.settle(decision, outcome="interrupted", used=None, now=AFTER)
        self.assertEqual(self.broker.unfinished("propose_patch"), [])
        self.assertTrue(acquire(self.world, "second", AFTER).allowed)

    def test_a_lease_without_an_executor_still_ends_by_itself(self) -> None:
        self.assertTrue(acquire(self.world, "second", END).allowed)

    def test_governance_can_confirm_that_it_stopped(self) -> None:
        decision = self.world.start(self.lease)
        self.refused("lease_still_held", self.confirm)
        self.world.end(self.lease)
        for who in ("writer", "second"):
            self.refused("role_not_held", self.confirm, who)
        self.assertEqual(self.world.acquire("second", write=True).reason, "writer_draining")
        self.confirm()
        done = self.world.store.records.history("task.settlement")
        self.assertEqual(len(done), 1)
        self.assertEqual([done[0]["payload"][name] for name in ("decision", "outcome", "stated_by", "used")],
                         [decision, "interrupted", "governance", None])
        self.assertEqual([item["role"] for item in done[0]["envelope"]["inputs"]], ["order"])
        self.assertTrue(self.world.acquire("second", write=True).allowed)
        # It may come back. It has no permission and cannot rewrite what was confirmed.
        self.refused("already_settled", self.broker.alive, decision, T1)
        self.refused("already_settled", self.broker.settle, decision, outcome="completed", used=NOTHING, now=T1)
        # Again changes nothing.
        self.confirm()
        self.assertEqual(len(self.world.store.records.history("task.settlement")), 1)

    def test_a_stalled_lease_does_not_come_back(self) -> None:
        """Without ending it, settling its silent executor would make it valid again."""
        self.world.start(self.lease)
        late = "2030-01-01T00:03:10Z"
        self.refused("executor_stalled", self.broker.require_live, self.lease, late)
        self.confirm(now=late)
        self.refused("lease_ended", self.broker.require_live, self.lease, late)

    def test_an_old_order_cannot_say_it(self) -> None:
        self.refused("schema_violation", self.confirm, version="1.0.0")

    def test_the_executors_own_report_says_so(self) -> None:
        decision = self.world.start(self.lease)
        done = self.broker.settle(decision, outcome="completed", used=None, now=T1)["payload"]
        self.assertEqual((done["stated_by"], done["within_ceiling"]), ("executor", None))
        self.assertIsNotNone(done["reserved"])

    def test_a_lost_receipt_does_not_block_the_paths_for_ever(self) -> None:
        decision = self.world.start(self.lease)
        self.world.end(self.lease)
        self.broker.ledger, kept = Ledger(), self.broker.ledger
        self.addCleanup(kept.close)
        self.refused("unknown_decision", self.broker.settle, decision, outcome="completed", used=NOTHING, now=T1)
        self.confirm()
        done = self.world.store.records.history("task.settlement")[0]["payload"]
        self.assertEqual((done["reserved"], done["within_ceiling"]), (None, None))


class AnyOrder(ContractTest):
    """Random work by two writers. A model that only remembers who was told what checks every step."""

    PATHS = ("src", "src/a", "src/a/b.py", "SRC/A", "docs", "docs/x.md")

    def walk(self, seed: int, steps: int = 60) -> set[str]:
        world, chance, seen = BrokerWorld(), random.Random(seed), set()
        clock = 60
        leases: dict[str, tuple[str, list[str], int]] = {}  # holder, paths, end
        ended: set[str] = set()
        running: dict[str, str] = {}  # decision: lease

        def now() -> str:
            return f"2030-01-01T00:{clock // 60:02}:{clock % 60:02}Z"

        def live(lease: str) -> bool:
            try:
                world.broker.require_live(lease, now())
            except ContractError:
                return False
            return True

        try:
            for _ in range(steps):
                step = chance.choice(("acquire", "acquire", "start", "settle", "end", "wait", "confirm"))
                if step == "wait":
                    clock = min(clock + chance.choice((1, 30, 130)), 1100)
                elif step == "acquire":
                    who, paths = chance.choice(("writer", "second")), [chance.choice(self.PATHS)]
                    end = min(clock + chance.choice((60, 300)), 1190)
                    blocked = {
                        lease for lease, (_, theirs, _) in leases.items()
                        if (live(lease) or lease in running.values()) and overlap(paths[0], theirs[0])
                    }
                    given = acquire(world, who, now(), paths=paths, expires_at=f"2030-01-01T00:{end // 60:02}:{end % 60:02}Z")
                    self.assertEqual(given.allowed, not blocked, (seed, given.reason))
                    seen.add(given.reason)
                    if given.lease:
                        leases[given.lease["envelope"]["subject"]["id"]] = (who, paths, end)
                elif step == "start" and leases:
                    lease = chance.choice(sorted(leases))
                    who, paths, _ = leases[lease]
                    allowed = live(lease)
                    receipt = world.patch(lease, who, now(), paths=paths).receipt
                    self.assertLessEqual(receipt["payload"]["allowed"], allowed, seed)
                    if receipt["payload"]["allowed"]:
                        running[world.broker.redeem(
                            receipt, operation="propose_patch", subject=receipt["payload"]["subject"], now=now(),
                            tracked=True).decision] = lease
                elif step == "settle" and running:
                    decision = chance.choice(sorted(running))
                    world.broker.settle(decision, outcome="completed", used=None, now=now())
                    del running[decision]
                elif step in ("end", "confirm") and leases:
                    lease = chance.choice(sorted(leases))
                    if step == "end":
                        world.end(lease, now=now())
                        ended.add(lease)
                    elif not live(lease):
                        world.end(lease, action="confirm_stopped", now=now(), schema_version="1.1.0")
                        running = {name: held for name, held in running.items() if held != lease}
                self.assertFalse({lease for lease in ended if live(lease)}, seed)
                self.assertEqual(world.broker.unfinished("propose_patch"), sorted(running), seed)
        finally:
            world.close()
        return seen

    def test_one_writer_at_any_time(self) -> None:
        seen = set().union(*(self.walk(seed) for seed in range(12)))
        self.assertGreaterEqual(seen, {"lease_granted", "writer_conflict", "writer_draining"})


if __name__ == "__main__":
    unittest.main()
