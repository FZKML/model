"""Several agents share one broker while things go wrong at random (#20).

Each seed is one fixed story: agents ask, work, fall silent, wake up, crash and are replaced; the
repository moves on and the broker process restarts. After every event the rules below must hold.
The rules look only at what the broker answered, not at its tables.
"""

import random
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from broker import overlap
from broker_support import LIMITS, REPOSITORY, BrokerWorld, ceiling
from fzkml_common import ContractError, parse_time
from support import ContractTest, digest

WHO = ("writer", "second")
SCOPES = (["src"], ["src/broker"], ["src/gateway"], ["docs"], ["Docs/a.md", "tests"])
STOPPED = ("lease_ended", "lease_expired", "revoked", "executor_stalled", "stale_policy_epoch", "stale_base")


@dataclass
class Agent:
    who: str
    task: str
    lease: str | None = None
    paths: list[str] = field(default_factory=list)
    decision: str | None = None
    silent_until: str = ""


class Story:
    def __init__(self, seed: int, directory: str, agents: int = 4) -> None:
        self.random = random.Random(seed)
        self.paths = [str(Path(directory) / name) for name in ("store", "ledger")]
        self.world = BrokerWorld(*self.paths)
        self.now = "2030-01-01T00:01:00Z"
        self.agents = [Agent(WHO[number % 2], f"synthetic:task:{number}") for number in range(agents)]
        self.head = 1
        self.writes: list[tuple[str, list[str]]] = []
        self.seen: Counter[str] = Counter()
        self.lost: list[str] = []

    def later(self, seconds: int) -> str:
        return (parse_time(self.now) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def event(self) -> None:
        self.now = self.later(self.random.randrange(1, 40))
        roll = self.random.random()
        if roll < 0.02:
            self.head += 1
            self.world.heads[REPOSITORY] = f"{self.head:040x}"
            self.seen["base_moved"] += 1
        elif roll < 0.05:
            heads, serial = dict(self.world.heads), self.world.serial
            self.world.close()
            self.world = BrokerWorld(*self.paths)
            self.world.heads.update(heads)
            self.world.serial = serial
            self.seen["restarted"] += 1
        elif roll < 0.10:
            self.world.broker.sweep(self.now)
        elif roll < 0.15 and self.lost:
            self.confirm(self.lost.pop(0))
        else:
            self.step(self.random.choice(self.agents))

    def confirm(self, lease: str) -> None:
        """Someone looked: the machine is gone. A lease may still be in force, so it is cancelled first."""
        self.world.end(lease, now=self.now)
        self.world.end(lease, action="confirm_stopped", now=self.now, schema_version="1.1.0")
        self.seen["confirmed"] += 1

    def step(self, agent: Agent) -> None:
        if self.now < agent.silent_until:
            return
        if agent.lease is None:
            self.ask(agent)
        elif agent.decision is None:
            self.begin(agent)
        else:
            self.work(agent)

    def ask(self, agent: Agent) -> None:
        paths = self.random.choice(SCOPES)
        proposal = self.world.proposal(
            agent.who, write=True, task=agent.task, paths=paths, expires_at=self.later(self.random.randrange(60, 900)),
            base_sha=self.world.heads[REPOSITORY], budget={**LIMITS, "actions": 2},
        )
        crossing = self.world.crossing(agent.who, proposal, not_before=self.now, expires_at=self.later(240))
        decision = self.world.broker.acquire(proposal, *crossing, self.now)
        self.seen[decision.reason] += 1
        if decision.lease:
            agent.lease, agent.paths = decision.lease["envelope"]["subject"]["id"], paths

    def begin(self, agent: Agent) -> None:
        assert agent.lease
        path = agent.paths[0] if agent.paths[0].endswith(".md") else agent.paths[0] + "/a.py"
        decision = self.world.patch(agent.lease, agent.who, self.now, paths=[path], ceiling=ceiling(tokens=100))
        self.seen[decision.reason] += 1
        if decision.allowed:
            agent.decision = self.world.broker.redeem(
                decision.receipt, operation="propose_patch", subject=digest("d"), now=self.now, tracked=True
            ).decision
        elif decision.reason != "stale_base" or self.random.random() < 0.5:
            self.leave(agent)

    def work(self, agent: Agent) -> None:
        assert agent.lease and agent.decision
        roll = self.random.random()
        if roll < 0.10:  # hangs, and may wake up long after its time
            agent.silent_until = self.later(self.random.randrange(30, 1200))
            self.seen["silent"] += 1
        elif roll < 0.15:  # gone for good: a new agent takes the seat and nobody reports back
            self.lost.append(agent.lease)
            agent.lease = agent.decision = None
            self.seen["vanished"] += 1
        elif roll < 0.25:
            self.world.end(agent.lease, now=self.now)
            self.seen["cancelled"] += 1
        else:
            try:
                self.world.broker.alive(agent.decision, self.now)
            except ContractError as error:
                assert error.code in STOPPED, error.code
                self.seen["stopped:" + error.code] += 1
                self.finish(agent, "cancelled")
                self.leave(agent)
                return
            self.writes.append((agent.lease, agent.paths))
            if roll > 0.7:
                self.finish(agent, "completed")

    def finish(self, agent: Agent, outcome: str) -> None:
        assert agent.decision
        self.world.broker.settle(agent.decision, outcome=outcome, used=ceiling(tokens=50), now=self.now)
        agent.decision = None

    def leave(self, agent: Agent) -> None:
        if agent.lease and self.random.random() < 0.7:
            self.world.end(agent.lease, agent.who, "release", self.now)
        agent.lease = None


class Stories(ContractTest):
    seeds: tuple[int, ...] = ()

    def one_writer_at_a_time(self, story: Story) -> None:
        """Once another lease wrote to a path, the earlier lease never writes there again."""
        lease, paths = story.writes[-1]
        passed = False
        for other, theirs in reversed(story.writes[:-1]):
            if other == lease:
                self.assertFalse(passed, "a replaced writer wrote again")
            elif any(overlap(mine, their) for mine in paths for their in theirs):
                passed = True

    def tell(self) -> None:
        seen: Counter[str] = Counter()
        for seed in self.seeds:
            with self.subTest(seed), tempfile.TemporaryDirectory() as directory:
                story = Story(seed, directory)
                try:
                    for _ in range(150):
                        before = len(story.writes)
                        story.event()
                        if len(story.writes) > before:
                            self.one_writer_at_a_time(story)
                    # Everyone is gone. Time ends every lease, but it does not say that an executor stopped.
                    story.now = story.later(1801)
                    story.world.broker.sweep(story.now)
                    for agent in story.agents:
                        try:
                            audit = story.world.broker.audit(agent.task, story.now)["payload"]
                        except ContractError as error:
                            self.assertEqual(error.code, "unknown_task")
                            continue
                        for lease in audit["leases"]:
                            self.assertTrue(lease["accounted"])
                            self.assertNotIn(lease["state"], ("ACTIVE", "PENDING"))
                            self.assertLessEqual(lease["used"]["actions"], lease["budget"]["actions"])
                    free = story.world.proposal(
                        write=True, task="synthetic:task:last", paths=["src", "docs", "tests"],
                        base_sha=story.world.heads[REPOSITORY], expires_at=story.later(60),
                    )
                    crossing = story.world.crossing("writer", free, not_before=story.now, expires_at=story.later(60))
                    left = [*story.lost, *(str(agent.lease) for agent in story.agents if agent.decision)]
                    if left:
                        self.assertEqual(story.world.broker.acquire(free, *crossing, story.now).reason, "writer_draining")
                        seen["held_at_the_end"] += 1
                    for lease in left:
                        story.confirm(lease)
                    self.assertEqual(story.world.broker.acquire(free, *crossing, story.now).reason, "lease_granted")
                    seen += story.seen
                finally:
                    story.world.close()
        # The stories are only worth something if the difficult things really happened in them.
        for name in (
            "lease_granted", "writer_conflict", "writer_draining", "stale_base", "base_moved", "restarted",
            "silent", "vanished", "cancelled", "budget_exhausted", "confirmed", "held_at_the_end",
            "stopped:executor_stalled", "stopped:lease_ended", "stopped:stale_base",
        ):
            self.assertGreater(seen[name], 0, name)


class FirstStories(Stories):
    seeds = (0, 1, 2)

    def test_stories(self) -> None:
        self.tell()


class MoreStories(Stories):
    seeds = (3, 4, 5)

    def test_stories(self) -> None:
        self.tell()


class SameStory(ContractTest):
    def test_the_same_seed_tells_the_same_story(self) -> None:
        def tell() -> tuple:
            with tempfile.TemporaryDirectory() as directory:
                story = Story(3, directory)
                for _ in range(60):
                    story.event()
                digests = [item["envelope"]["digest"] for item in story.world.ledger.history("task.decision")]
                story.world.close()
                return digests, story.writes, story.seen

        self.assertEqual(tell(), tell())
