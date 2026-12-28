"""Time, memory and reconciliation of synthetic attempts: python3 tests/gateway_measure.py [count]

The provider is a mock, so this measures the bookkeeping around a model and nothing about a model.
"""

import json
import resource
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from gateway import Gateway
from gateway.provider import Reply
from test_gateway_recovery import AFTER, SAID, RecoveryWorld, Silent, Watched
from trust_support import T1


class _Ended(BaseException):
    pass


class _Dies(Watched):
    def complete(self, call: Any, step: Any) -> Reply:
        self._note("complete")
        raise _Ended


def spread(values: list[float]) -> dict[str, float]:
    """Median and p95 in milliseconds, nearest rank."""
    ordered = sorted(values)
    ranks = {"p50": 50, "p95": 95}
    return {name: round(1000 * ordered[-(-len(ordered) * rank // 100) - 1], 2) for name, rank in ranks.items()}


def measure(count: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as directory:
        world = RecoveryWorld(Path(directory))
        world.waits = Gateway.poll_seconds, Gateway.grace_seconds
        stages: dict[str, list[float]] = {}
        whole, cancelled, died = [], [], 0
        for number in range(count):
            if number % 200 == 0:
                world.renew(200)
            request, decision = world.ready()
            began = time.perf_counter()
            if number % 20 == 7:
                try:
                    world.go(request, decision, provider=_Dies(world))
                except _Ended:
                    died += 1
                continue
            result = world.go(request, decision, [Reply(None, "stop", SAID, (), -1, 1)] if number % 20 == 13 else ())  # type: ignore[arg-type]
            whole.append(time.perf_counter() - began)
            for name, seconds in result.seconds.items():
                stages.setdefault(name, []).append(seconds)
        began = time.perf_counter()
        recovered = world.recovery().recover(AFTER)
        recovery = time.perf_counter() - began
        began = time.perf_counter()
        again = world.recovery().recover(AFTER)
        repeated = time.perf_counter() - began
        # A provider that never reports a step, and a lease that ends while it hangs.
        for _ in range(20):
            world.renew()
            provider = Silent(world, "complete")
            moment: list[float] = []
            request, decision = world.ready()

            def end(moment: list[float] = moment) -> None:
                world.end(world.name)
                moment.append(time.perf_counter())

            world.ticks = [T1] * 5 + [end]
            result = world.go(request, decision, provider=provider)
            cancelled.append(time.perf_counter() - moment[0])
            assert result.reason == "lease_ended"
            provider.gone.set()
            for _, thread in world.used._abandoned:
                thread.join()
        account = world.recovery().account()
        states: dict[str, int] = {}
        for row in account["attempts"]:
            states[row["state"]] = states.get(row["state"], 0) + 1
        held = world.budget.charged()
        found = {
            "attempts": count, "killed": died, "recovered": len(recovered.ended), "recovered_again": len(again.ended),
            "states": states, "unplanned": len(account["unplanned"]),
            "ledger_equals_budget": held == account["known"]["cost_microunits"] + account["unresolved_at_most_microunits"],
            "generations": world.contacts().count("complete"),
            "whole_ms": spread(whole), "stages_ms": {name: spread(values) for name, values in stages.items()},
            "recovery_ms": round(1000 * recovery, 1), "nothing_to_recover_ms": round(1000 * repeated, 1),
            "stop_after_lease_end_ms": spread(cancelled),
            "poll_seconds": world.used.poll_seconds, "grace_seconds": world.used.grace_seconds,
            "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            "threads_left": threading.active_count() - 1,
        }
        world.close()
        return found


if __name__ == "__main__":
    print(json.dumps(measure(int(sys.argv[1]) if sys.argv[1:] else 100), indent=2))
