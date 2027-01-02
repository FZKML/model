"""Offline integer-time scheduling over scripted service work. No provider is called."""

from __future__ import annotations

import heapq
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

from fzkml_common import ContractError, canonical, sha256
from observability import Reservations

OUTCOMES = ("on_time", "late", "failed", "cancelled", "expired", "refused", "unknown", "never_started")
SCALE = 1000


@dataclass(frozen=True)
class Attempt:
    milliseconds: int | None
    succeeds: bool = True


@dataclass(frozen=True)
class Request:
    arrives: int
    reserved_bytes: int
    deadline_ms: int
    wait_ms: int
    lease_ms: int
    attempts: tuple[Attempt, ...]
    cancel_ms: int | None = None
    retry_ms: int = 0
    priority: int = 0
    batch_tokens: int = 1


@dataclass(frozen=True)
class Schedule:
    order: str = "fifo"
    hard_deadline: bool = False
    batch_window_ms: int = 0
    rates_per_mille: tuple[int, ...] = (SCALE,)
    """Each running sequence's service rate at concurrency 1, 2, etc. The final rate extends to higher counts."""


@dataclass(frozen=True)
class Limits:
    reserved_bytes: int
    sequences: int
    waiting: int
    batch_tokens: int


@dataclass(frozen=True)
class Event:
    time_ms: int
    request: int
    kind: str
    attempt: int
    reason: str | None = None


@dataclass(frozen=True)
class Outcome:
    status: str
    reason: str
    finished_ms: int
    starts: int
    queue_ms: int
    service_ms: int
    deadline_missed: bool


@dataclass(frozen=True)
class Simulation:
    outcomes: tuple[Outcome, ...]
    events: tuple[Event, ...]
    payload: dict[str, Any]


def _spread(values: list[int]) -> dict[str, int | None]:
    ordered = sorted(values)
    return {"count": len(ordered), **{
        f"p{p}": ordered[-(-len(ordered) * p // 100) - 1] if ordered else None for p in (50, 95, 99)
    }}


def _integer(values: Sequence[int], minimum: int = 0) -> bool:
    return all(type(value) is int and value >= minimum for value in values)


def simulate_deadlines(requests: Sequence[Request], limits: Limits, schedule: Schedule = Schedule()) -> Simulation:
    """Simulate a single host. FIFO is stable and has no overtaking at the head.

    At each millisecond finish completed attempts and release their reservations first.
    Cancellation is next, then deadline and lease expiry, then admissions and dispatch.
    A completion exactly at the deadline succeeds. A queued task cannot start at its total
    deadline. Work uses fixed-point units and advances only between events.
    """
    if not (_integer((limits.reserved_bytes, limits.sequences, limits.waiting, limits.batch_tokens))
            and schedule.order in ("fifo", "deadline", "priority")
            and _integer((schedule.batch_window_ms,)) and type(schedule.hard_deadline) is bool
            and schedule.rates_per_mille and _integer(schedule.rates_per_mille, 1)
            and max(schedule.rates_per_mille) <= SCALE):
        raise ContractError("invalid_schedule")
    for item in requests:
        if not (_integer((item.arrives, item.wait_ms, item.lease_ms, item.retry_ms))
                and _integer((item.reserved_bytes, item.deadline_ms, item.batch_tokens), 1)
                and type(item.priority) is int and (item.cancel_ms is None or _integer((item.cancel_ms,)))
                and all((a.milliseconds is None or _integer((a.milliseconds,))) and type(a.succeeds) is bool
                        for a in item.attempts)):
            raise ContractError("invalid_job")
    return _Replay(requests, limits, schedule).run()


@dataclass
class _Running:
    key: int
    started: int
    left: int


# Order for external arrivals with identical clocks. Running stops are processed separately.
_CANCEL, _DEADLINE, _QUEUE, _ARRIVAL, _RETRY = range(5)


class _Replay:
    def __init__(self, requests: Sequence[Request], limits: Limits, schedule: Schedule) -> None:
        self.jobs, self.limits, self.schedule = requests, limits, schedule
        self.memory = Reservations(limits.reserved_bytes)
        self.external: list[tuple[int, int, int, int]] = []
        self.pending: list[tuple[int, int, int]] = []
        self.waiting: dict[int, tuple[int, int]] = {}
        self.running: dict[int, _Running] = {}
        self.done: dict[int, Outcome] = {}
        self.missed: set[int] = set()
        self.events: list[Event] = []
        self.starts: Counter[int] = Counter()
        self.queues: Counter[int] = Counter()
        self.services: Counter[int] = Counter()
        self.active_tokens = self.peak_tokens = self.peak_running = self.peak_waiting = 0
        self.blocked_ms = self.retries = 0
        for i, job in enumerate(requests):
            self._event(job.arrives, _ARRIVAL, i)
            self._event(self.deadline(i), _DEADLINE, i)
            if job.cancel_ms is not None:
                self._event(job.arrives + job.cancel_ms, _CANCEL, i)

    def deadline(self, i: int) -> int:
        return self.jobs[i].arrives + self.jobs[i].deadline_ms

    def _event(self, time: int, kind: int, i: int, generation: int = 0) -> None:
        heapq.heappush(self.external, (time, kind, i, generation))

    def _trace(self, time: int, i: int, kind: str, reason: str | None = None) -> None:
        self.events.append(Event(time, i, kind, self.starts[i], reason))

    def _finish(self, now: int, i: int, status: str, reason: str) -> None:
        if i in self.waiting:
            since, _ = self.waiting.pop(i)
            self.queues[i] += now - since
        self._trace(now, i, "terminal", reason)
        self.done[i] = Outcome(status, reason, now, self.starts[i], self.queues[i], self.services[i], i in self.missed)

    def _stop(self, now: int, i: int) -> None:
        running = self.running.pop(i)
        self.memory.release(running.key)
        self.active_tokens -= self.jobs[i].batch_tokens
        self.services[i] += now - running.started
        self._trace(now, i, "release")

    def _failed(self, now: int, i: int, reason: str) -> None:
        job = self.jobs[i]
        retry = now + job.retry_ms
        if self.starts[i] < len(job.attempts) and retry < self.deadline(i):
            self.retries += 1
            self._trace(now, i, "retry_scheduled", reason)
            self._event(retry, _RETRY, i)
        else:
            status = "expired" if reason == "lease_expired" else "failed"
            self._finish(now, i, status, reason)

    def _fits(self, i: int) -> bool:
        job = self.jobs[i]
        return (len(self.running) < self.limits.sequences and self.memory.fits(job.reserved_bytes)
                and self.active_tokens + job.batch_tokens <= self.limits.batch_tokens)

    def _queue(self, now: int, i: int) -> None:
        job, generation = self.jobs[i], self.starts[i]
        if generation >= len(job.attempts):
            self._finish(now, i, "never_started", "no_attempt_planned")
        elif job.attempts[generation].milliseconds is None:
            self._finish(now, i, "unknown", "service_duration_unknown")
        elif not self.limits.sequences or job.reserved_bytes > self.limits.reserved_bytes or job.batch_tokens > self.limits.batch_tokens:
            self._finish(now, i, "refused", "resource_limit")
        else:
            rank = {"fifo": now, "deadline": self.deadline(i), "priority": -job.priority}[self.schedule.order]
            heapq.heappush(self.pending, (rank, now, i))
            self.waiting[i] = (now, generation)
            if job.wait_ms:
                self._event(now + job.wait_ms, _QUEUE, i, generation)

    def _head(self) -> int | None:
        while self.pending and self.pending[0][2] not in self.waiting:
            heapq.heappop(self.pending)
        return self.pending[0][2] if self.pending else None

    def _batch_wake(self, now: int) -> int | None:
        i = self._head()
        if (i is None or self.running or not self.schedule.batch_window_ms
                or len(self.waiting) >= self.limits.sequences or not self.limits.waiting or not self.jobs[i].wait_ms):
            return None
        wake = min(self.waiting[i][0] + self.schedule.batch_window_ms, self.deadline(i) - 1,
                   self.waiting[i][0] + self.jobs[i].wait_ms - 1)
        return wake if wake > now else None

    def _dispatch(self, now: int) -> None:
        if self._batch_wake(now) is not None:
            return
        while (i := self._head()) is not None and self._fits(i):
            heapq.heappop(self.pending)
            since, _ = self.waiting.pop(i)
            self.queues[i] += now - since
            job = self.jobs[i]
            length = job.attempts[self.starts[i]].milliseconds
            assert length is not None
            self.starts[i] += 1
            key = self.memory.reserved
            self.memory.reserve(key, job.reserved_bytes)
            self.running[i] = _Running(key, now, length * SCALE)
            self.active_tokens += job.batch_tokens
            self.peak_tokens = max(self.active_tokens, self.peak_tokens)
            self.peak_running = max(len(self.running), self.peak_running)
            self._trace(now, i, "start")

    def run(self) -> Simulation:
        previous = 0
        while len(self.done) != len(self.jobs):
            active = list(self.running)
            rate = self.schedule.rates_per_mille[min(len(active), len(self.schedule.rates_per_mille)) - 1] if active else SCALE
            candidates = [self.external[0][0]] if self.external else []
            candidates += [previous + -(-self.running[i].left // rate) for i in active]
            candidates += [self.running[i].started + self.jobs[i].lease_ms for i in active]
            if (wake := self._batch_wake(previous)) is not None:
                candidates.append(wake)
            now = min(candidates)
            head = self._head()
            if head is not None and not self._fits(head) and any(self._fits(i) for i in self.waiting if i != head):
                self.blocked_ms += now - previous
            for i in active:
                self.running[i].left -= rate * (now - previous)
                if self.running[i].left <= 0:
                    self._trace(now, i, "finish")
                    self._stop(now, i)
                    if self.jobs[i].attempts[self.starts[i] - 1].succeeds:
                        late = now > self.deadline(i)
                        self._finish(now, i, "late" if late else "on_time", "completed")
                    else:
                        self._failed(now, i, "service_failed")

            newcomers = self._arrivals_and_stops(now)
            self._dispatch(now)
            for i in newcomers:
                if i in self.waiting and not self.jobs[i].wait_ms:
                    self._trace(now, i, "queue_timeout")
                    self._finish(now, i, "expired", "queue_timeout")
            excess = max(len(self.waiting) - self.limits.waiting, 0)
            for i in [i for i in newcomers if i in self.waiting][-excess:] if excess else ():
                self._finish(now, i, "refused", "queue_full")
            self.peak_waiting = max(self.peak_waiting, len(self.waiting))
            previous = now
        return self._report()

    def _arrivals_and_stops(self, now: int) -> list[int]:
        incoming = []
        while self.external and self.external[0][0] == now:
            _, kind, i, generation = heapq.heappop(self.external)
            if i in self.done:
                continue
            if kind in (_ARRIVAL, _RETRY):
                incoming.append((kind, i))
            elif kind == _CANCEL:
                if now == self.jobs[i].arrives:
                    self._trace(now, i, "arrival")
                self._trace(now, i, "cancel")
                if i in self.running:
                    self._stop(now, i)
                self._finish(now, i, "cancelled", "cancelled")
            elif kind == _DEADLINE:
                self._trace(now, i, "deadline")
                self.missed.add(i)
                if i not in self.running or self.schedule.hard_deadline:
                    if i in self.running:
                        self._stop(now, i)
                    self._finish(now, i, "expired", "total_deadline")
            elif i in self.waiting and self.waiting[i][1] == generation:
                self._trace(now, i, "queue_timeout")
                self._finish(now, i, "expired", "queue_timeout")
        for i, item in list(self.running.items()):
            if now == item.started + self.jobs[i].lease_ms:
                self._trace(now, i, "lease")
                self._stop(now, i)
                self._failed(now, i, "lease_expired")
        # A zero-backoff lease retry becomes eligible after the lease is stopped.
        while self.external and self.external[0][0] == now:
            _, _, i, _ = heapq.heappop(self.external)
            incoming.append((_RETRY, i))
        for kind, i in incoming:
            if i not in self.done:
                self._trace(now, i, "arrival" if kind == _ARRIVAL else "retry")
                self._queue(now, i)
        return [i for _, i in incoming]

    def _report(self) -> Simulation:
        if self.running or self.waiting or self.memory.outstanding or self.memory.reserved != self.memory.released:
            raise ContractError("reservation_lost")
        rows = tuple(self.done[i] for i in range(len(self.jobs)))
        counts = Counter(row.status for row in rows)
        span = max((row.finished_ms for row in rows), default=0) - min((j.arrives for j in self.jobs), default=0)
        trace = tuple(self.events)
        binding = {
            "limits": asdict(self.limits),
            "schedule": {**asdict(self.schedule), "rates_per_mille": list(self.schedule.rates_per_mille)},
        }
        request_rows = [{**asdict(j), "attempts": [asdict(a) for a in j.attempts]} for j in self.jobs]
        return Simulation(rows, trace, {
            **binding, "requests": sha256(canonical(request_rows)), "events": sha256(canonical([asdict(e) for e in trace])),
            "arrived": len(rows), "outcomes": {name: counts[name] for name in OUTCOMES},
            "deadline_misses": sum(row.deadline_missed or row.status == "late" for row in rows),
            "never_dispatched": sum(not row.starts for row in rows),
            "mean_completed_per_1000_seconds": (counts["on_time"] + counts["late"]) * 1_000_000 // span if span else None,
            "elapsed_ms": span, "queue_ms": _spread([row.queue_ms for row in rows if row.starts or row.queue_ms]),
            "service_ms": _spread([row.service_ms for row in rows if row.starts]),
            "end_to_end_ms": _spread([row.finished_ms - job.arrives for job, row in zip(self.jobs, rows, strict=True)]),
            "peak": {"reserved_bytes": self.memory.peak, "running": self.peak_running, "waiting": self.peak_waiting,
                     "batch_tokens": self.peak_tokens},
            "head_of_line_ms": self.blocked_ms, "retries": self.retries,
            "reserved": self.memory.reserved, "released": self.memory.released, "outstanding_bytes": self.memory.outstanding,
        })
