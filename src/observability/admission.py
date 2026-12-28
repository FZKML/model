"""A simulated queue in front of a fixed amount of memory (#161).

It tests the rules for reserving, waiting, cancelling and releasing. Every time in it is invented, so it says how long
requests would wait under those times, and nothing about the speed of a model.
"""

import heapq
from collections import Counter, deque
from collections.abc import Sequence
from dataclasses import astuple, dataclass

from fzkml_common import ContractError, Record, canonical, seal, sha256

ADMISSION = "metrics.admission"
OUTCOMES = (
    "completed", "cancelled_running", "lease_expired", "cancelled_waiting", "deadline_expired", "queue_full", "too_large",
)
# At one moment, memory is given back first, then requests give up, and only then new ones arrive.
_END, _LEAVE, _ARRIVE = 0, 1, 2


class Reservations:
    """Memory that is promised to requests. Each promise is given back exactly once."""

    def __init__(self, limit: int) -> None:
        if type(limit) is not int or limit < 0:
            raise ContractError("invalid_limit")
        self.limit = limit
        self.outstanding = self.peak = self.reserved = self.released = 0
        self._held: dict[int, int] = {}
        self._done: set[int] = set()

    def fits(self, amount: int) -> bool:
        return self.outstanding + amount <= self.limit

    def reserve(self, key: int, amount: int) -> None:
        if type(amount) is not int or amount < 1:
            raise ContractError("invalid_amount")
        if key in self._held or key in self._done:
            raise ContractError("already_reserved")
        if not self.fits(amount):
            raise ContractError("capacity_exceeded")
        self._held[key] = amount
        self.outstanding += amount
        self.peak = max(self.peak, self.outstanding)
        self.reserved += 1

    def release(self, key: int) -> None:
        if key in self._done:
            raise ContractError("already_settled")
        if key not in self._held:
            raise ContractError("unknown_reservation")
        self.outstanding -= self._held.pop(key)
        self._done.add(key)
        self.released += 1


@dataclass(frozen=True)
class Job:
    """One request. All times are invented milliseconds, and the last three count from its arrival or start."""

    arrives: int
    amount: int
    """Bytes to reserve, from ``request_bytes``."""
    takes: int
    waits: int
    """It leaves the queue after this long."""
    lease: int
    """Its mock lease ends this long after the start, and the work with it."""
    cancelled: int | None = None
    """It is cancelled this long after its arrival, waiting or running."""


@dataclass(frozen=True)
class Rules:
    limit_bytes: int
    most_running: int
    most_waiting: int


def _delays(values: list[int]) -> dict[str, int | None]:
    values = sorted(values)

    def rank(percent: int) -> int | None:
        return values[-(-len(values) * percent // 100) - 1] if values else None

    return {"count": len(values), "median": rank(50), "p95": rank(95), "highest": rank(100)}


def simulate(jobs: Sequence[Job], rules: Rules, *, now: str, policy_epoch: int) -> Record:
    """Serve strictly in order of arrival. A large request at the front is not overtaken, so it cannot starve."""
    if rules.most_running < 0 or rules.most_waiting < 0 or any(
        type(value) is not int or value < 0 for job in jobs for value in astuple(job) if value is not None
    ) or any(job.amount < 1 for job in jobs):
        raise ContractError("invalid_job")
    memory = Reservations(rules.limit_bytes)
    events = [(job.arrives, _ARRIVE, at, "") for at, job in enumerate(jobs)]
    heapq.heapify(events)
    queue: deque[int] = deque()
    waiting: set[int] = set()
    running: set[int] = set()
    ended: dict[int, str] = {}
    delays, given_up = [], []
    most_running = most_waiting = 0

    def start(clock: int) -> None:
        nonlocal most_running
        while queue:
            at = queue[0]
            if at not in waiting:
                queue.popleft()
                continue
            job = jobs[at]
            if len(running) >= rules.most_running or not memory.fits(job.amount):
                return
            memory.reserve(at, job.amount)
            queue.popleft()
            waiting.discard(at)
            running.add(at)
            most_running = max(most_running, len(running))
            delays.append(clock - job.arrives)
            stops = [(clock + job.takes, "completed"), (clock + job.lease, "lease_expired")]
            if job.cancelled is not None:
                stops.append((job.arrives + job.cancelled, "cancelled_running"))
            # Done in time counts as done, even if the lease ends at the same moment.
            when, why = min(stops, key=lambda item: item[0])
            heapq.heappush(events, (when, _END, at, why))

    while events:
        clock, kind, at, why = heapq.heappop(events)
        job = jobs[at]
        if kind == _END:
            memory.release(at)
            running.discard(at)
            ended[at] = why
        elif kind == _LEAVE:
            if at not in waiting:
                continue
            waiting.discard(at)
            given_up.append(clock - job.arrives)
            ended[at] = why
        elif job.amount > rules.limit_bytes or not rules.most_running:
            ended[at] = "too_large"
        else:
            # Whoever can start at once needs no place in the queue.
            free = not waiting and len(running) < rules.most_running and memory.fits(job.amount)
            if not free and len(waiting) >= rules.most_waiting:
                ended[at] = "queue_full"
                continue
            queue.append(at)
            waiting.add(at)
            leaves = [(job.arrives + job.waits, "deadline_expired")]
            if job.cancelled is not None:
                leaves.append((job.arrives + job.cancelled, "cancelled_waiting"))
            when, why = min(leaves, key=lambda item: item[0])
            if not free:
                most_waiting = max(most_waiting, len(waiting))
                heapq.heappush(events, (when, _LEAVE, at, why))
        # Everything that ends at this moment ends before the next request starts.
        if not events or (events[0][0], events[0][1]) > (clock, _END):
            start(clock)

    if waiting or running or memory.outstanding or memory.reserved != memory.released or len(ended) != len(jobs):
        raise ContractError("reservation_lost")
    found = Counter(ended.values())
    return seal(
        kind=ADMISSION, subject_id="metrics:admission", purpose="evidence", actor={"id": "producer:capacity", "role": "producer"},
        policy_epoch=policy_epoch, created_at=now, outcome="NO_DECISION", reasons=["simulated_times"], invalidated_by=["rules_changed"],
        payload={
            "schema_version": "1.0.0", "simulated": True, "model_throughput": None,
            "jobs": sha256(b"".join(canonical(list(astuple(job))) for job in jobs)),
            "rules": {"limit_bytes": rules.limit_bytes, "most_running": rules.most_running, "most_waiting": rules.most_waiting},
            "arrived": len(jobs), "started": len(delays), "outcomes": {name: found[name] for name in OUTCOMES},
            "queue_delay_ms": _delays(delays), "gave_up_after_ms": _delays(given_up),
            "peak": {"outstanding_bytes": memory.peak, "running": most_running, "waiting": most_waiting},
            "reserved": memory.reserved, "released": memory.released, "left_outstanding_bytes": memory.outstanding,
        },
    )
