"""One world with a broker, a mock worker, a parser and a synthetic repository. Nothing in it is real."""

import sys
import tempfile
import time
from collections.abc import Callable
from typing import Any

from broker_support import LIMITS, ceiling
from parsing_support import TEXT, ParsingWorld
from patch_support import FIXED, PatchWorld
from task_pipeline import Pipeline, Result, Task

EDIT: dict[str, bytes | None] = {"src/sum.py": FIXED}


class Prepared:
    """Everything one task needs, each part from whoever may give it."""

    def __init__(self, world: "PipelineWorld", data: bytes = TEXT, edit: Any = None, who: str = "writer",
                 paths: tuple[str, ...] = ("src",), **options: Any) -> None:
        self.world, self.data, self.who = world, data, who
        self.source = options.pop("source", None) or world.document(data)
        self.lease = world.pipeline_lease(*paths, who=who, **options)
        self.task = Task(world.request(self.source), world.image(), self.lease, EDIT if edit is None else edit)
        self.serial = world.store.records.count("pipeline.task")
        self.reads = 0

    def read(self) -> bytes:
        self.reads += 1
        return self.data

    def grant(self) -> "Prepared":
        _, job = self.world.pipeline.request(self.task)
        self.decision = self.world.act(
            self.lease, self.who, operation="run_worker", paths=[], subject=job["envelope"]["digest"], now=self.world.time,
            ceiling=ceiling(cpu_seconds=60, output_bytes=1 << 20)).receipt
        self.world.pipeline.grant(self.task, self.decision)
        return self

    def release(self) -> Any:
        return self.world.speak(self.who, "task.order", {"lease": self.lease, "action": "release"})

    def options(self) -> dict[str, Any]:
        return {
            "decision": self.decision, "crossing": ParsingWorld.permit(self.world, self.task.request, self.serial % 60),
            "rights": self.world.rights(self.source, self.world.time), "release": self.release(),
        }

    def run(self, read: Callable[[], bytes] | None = None, **changes: Any) -> Result:
        return self.world.pipeline.run(self.task, read or self.read, **{**self.options(), **changes})


class PipelineWorld(PatchWorld, ParsingWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:", directory: str | None = None, **repository: Any) -> None:
        super().__init__(store, ledger, directory, **repository)
        self.pipeline = Pipeline(self.parsing, self.runner, self.repairs)
        self.parse_in_worker()

    def pipeline_lease(self, *paths: str, who: str = "writer", **changes: Any) -> str:
        return self.lease(who, self.time, **{
            "write": True, "paths": list(paths), "base_sha": self.base, "worker_profile": "document_parsing",
            "operations": ["run_worker", "propose_patch"], "budget": {**LIMITS, "output_bytes": 4 << 20}, **changes})

    def left_over(self) -> list[Any]:
        """Files, open runs, open copies and live leases. Empty when a task has really ended."""
        latest = {}
        for kind in ("task.lease", "repair.worktree", "worker.run"):
            for item in self.store.records.history(kind):
                latest[item["envelope"]["subject"]["id"]] = item
        return [
            *self.runner.workspaces.leftovers(), *self.repairs.workspaces.leftovers(),
            *(name for name, item in latest.items() if item["payload"].get("state") in ("ACTIVE", "PENDING", "OPEN")
              or item["payload"].get("teardown", "CLEAN") != "CLEAN"),
        ]


def states(world: PipelineWorld) -> list[str]:
    return [item["payload"]["state"] for item in world.store.records.history("pipeline.task")]


def measure(count: int) -> None:
    """Time ``count`` tasks one after another, with records on disk. A mock says nothing about a real worker."""
    with tempfile.TemporaryDirectory() as directory:
        world = PipelineWorld(f"{directory}/store", f"{directory}/ledger", directory)
        taken = []
        for number in range(count):
            begin = time.perf_counter()
            result = Prepared(world, b"Synthetic text %d.\n" % number, task=f"synthetic:task:{number}").grant().run()
            taken.append(time.perf_counter() - begin)
            if not result.succeeded:
                raise SystemExit(f"task {number} failed: {result.record['payload']['reason']}")
        left = world.left_over()
        world.close()
    first, last = sum(taken[:10]), sum(taken[-10:])
    taken.sort()
    print(f"{count} tasks, 0 failed, {len(left)} left over: median {taken[count // 2] * 1000:.0f} ms, "
          f"p95 {taken[-(-count * 95 // 100) - 1] * 1000:.0f} ms, total {sum(taken):.1f} s; "
          f"first ten {first * 100:.0f} ms, last ten {last * 100:.0f} ms on average")


if __name__ == "__main__":
    measure(int(sys.argv[1]) if len(sys.argv) > 1 else 100)
