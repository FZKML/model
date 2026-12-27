"""One world with a broker, a mock worker, a parser and a synthetic repository. Nothing in it is real."""

import json
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from broker_support import LIMITS, ceiling
from parsing_support import TEXT, ParsingWorld
from patch_support import FIXED, PatchWorld, run_git
from patches import make_plan
from task_pipeline import Captured, Pipeline, Proposed, Proposing, Result, Shown, Task, Work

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


class Proposal:
    """A plan by one agent, and the other agent's permission and evidence for carrying it out."""

    def __init__(self, world: "PipelineWorld", kind: str, edit: dict[str, bytes | None], before: Any = None,
                 after: Any = None, original: Any = None, *, reviewed: bool = False, planned: Any = None,
                 targets: Any = None, test_map: Any = None, who: str = "writer",
                 paths: tuple[str, ...] = ("src", "tests", "docs", "requirements.txt"), **options: Any) -> None:
        self.world, self.who, self.reviewed = world, who, reviewed
        self.outcomes = before, after, original
        reader = world.lease("second", world.time, paths=["src", "tests", "docs", "requirements.txt"], base_sha=world.base, **options)
        known = run_git(world.source, "ls-tree", "-r", "--name-only", world.base).splitlines()
        self.plan = make_plan(world.broker, reader, kind=kind, goal="Synthetic goal", now=world.time, steps=[
            {"path": path, "change": "deleted" if data is None else "modified" if path in known else "added",
             "why": "Synthetic reason"} for path, data in (planned or edit).items()])
        world.end(reader, now=world.time)
        self.lease = world.pipeline_lease(*paths, who=who, **options)
        self.work = Work(self.plan, self.lease, edit, 145)
        self.targets = targets or {"repair": ["test_add"], "feature": ["test_double"]}.get(kind, [])
        self.test_map = test_map if test_map is not None else {path: self.targets for path in edit}
        self.captured: Captured | None = None

    def permit(self, captured: Captured, **changes: Any) -> Any:
        change = captured.change
        return self.world.patch(self.lease, self.who, self.world.time, **{
            "subject": change.digest, "paths": change.paths, "ceiling": ceiling(output_bytes=len(change.diff)), **changes,
        }).receipt

    def show(self, captured: Captured) -> Shown:
        self.captured = captured
        trees = captured.before, captured.after, captured.original
        try:
            before, after, original = (
                self.world.evidence(tree, outcomes) if tree and outcomes else None
                for tree, outcomes in zip(trees, self.outcomes, strict=True)
            )
        finally:
            self.world.end_test_leases()
        return Shown(
            self.permit(captured), before, after, self.targets, self.test_map, ["Synthetic run on a mock worker"], original,
            policy_review=self.world.approve("edit_protected_path", {
                "id": self.plan["payload"]["task"], "digest": captured.change.digest}) if self.reviewed else None,
        )

    def release(self) -> Any:
        return self.world.speak(self.who, "task.order", {"lease": self.lease, "action": "release"})

    def run(self, show: Any = None) -> Proposed:
        return self.world.proposing.run(self.work, show or self.show, self.release())


class PipelineWorld(PatchWorld, ParsingWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:", directory: str | None = None, **repository: Any) -> None:
        super().__init__(store, ledger, directory, **repository)
        self.pipeline = Pipeline(self.parsing, self.runner, self.repairs)
        self.proposing = Proposing(self.pipeline)
        self.parse_in_worker()

    def pipeline_lease(self, *paths: str, who: str = "writer", **changes: Any) -> str:
        return self.lease(who, self.time, **{
            "write": True, "paths": list(paths), "base_sha": self.base, "worker_profile": "document_parsing",
            "operations": ["run_worker", "propose_patch"], "budget": {**LIMITS, "output_bytes": 4 << 20}, **changes})

    def end_test_leases(self) -> None:
        """Every test run of ``evidence`` has a lease of its own, which only runs workers."""
        records = self.store.records
        for name in {item["envelope"]["subject"]["id"] for item in records.history("task.lease")}:
            lease = records.head("task.lease", name)
            if lease and lease["payload"]["operations"] == ["run_worker"] and lease["payload"]["state"] == "ACTIVE":
                self.end(name, now=self.time)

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


def states(world: PipelineWorld, kind: str = "pipeline.task") -> list[str]:
    return [item["payload"]["state"] for item in world.store.records.history(kind)]


class _Killed(BaseException):
    """Stands for a process that is gone."""


def measure(count: int) -> dict[str, Any]:
    """Run ``count`` tasks one after another, with records on disk. A mock says nothing about a real worker.

    Seconds are what this program needed. ``mock`` is the part spent inside the mock worker, and everything else
    is orchestration. ``simulated`` is what the mock said it had used, which is a fixed number for each run.
    """
    with tempfile.TemporaryDirectory() as directory:
        world = PipelineWorld(f"{directory}/store", f"{directory}/ledger", directory)
        inside = 0.0

        def timed(real: Callable[..., Any]) -> Callable[..., Any]:
            def call(*given: Any) -> Any:
                nonlocal inside
                begin = time.perf_counter()
                try:
                    return real(*given)
                finally:
                    inside += time.perf_counter() - begin
            return call

        for name in ("start", "run", "destroy"):
            setattr(world.backend, name, timed(getattr(world.backend, name)))
        taken, mocked, left = [], [], 0
        for number in range(count):
            begin, before = time.perf_counter(), inside
            result = Prepared(world, b"Synthetic text %d.\n" % number, task=f"synthetic:task:{number}").grant().run()
            mocked.append(inside - before)
            taken.append(time.perf_counter() - begin - mocked[-1])
            if not result.succeeded:
                raise SystemExit(f"task {number} failed: {result.record['payload']['reason']}")
            left += len(world.runner.workspaces.leftovers()) + len(world.repairs.workspaces.leftovers())
        usage = [run["payload"]["usage"] for run in world.store.records.history("worker.run") if run["payload"]["usage"]]
        left += len(world.left_over())

        def recover(releases: Any) -> float:
            begin = time.perf_counter()
            world.pipeline.recover(releases)
            return time.perf_counter() - begin

        idle = [recover({}) for _ in range(3)]
        broken = []

        def die(path: Any, step: Any) -> None:
            raise _Killed

        destroy = world.runner._destroy
        for number in range(3):
            prepared = Prepared(world, b"Interrupted %d.\n" % number, task=f"synthetic:lost:{number}").grant()
            world.parse_in_worker(die)
            world.runner._destroy = destroyed_by_nobody  # type: ignore[method-assign]
            try:
                prepared.run()
            except _Killed:
                pass
            world.runner._destroy = destroy  # type: ignore[method-assign]
            broken.append(recover({prepared.lease: prepared.release()}))
            left += len(world.left_over())
            world.parse_in_worker()
        size = sum(path.stat().st_size for path in Path(directory).glob("*") if path.is_file())
        world.close()
    ordered, tenth = sorted(taken), max(count // 10, 1)
    return {
        "tasks": count, "failed": 0, "left_over": left,
        "orchestration_ms": {
            "median": round(ordered[count // 2] * 1000), "p95": round(ordered[-(-count * 95 // 100) - 1] * 1000),
            "first_tenth_mean": round(sum(taken[:tenth]) / tenth * 1000),
            "last_tenth_mean": round(sum(taken[-tenth:]) / tenth * 1000), "total_s": round(sum(taken), 1),
        },
        "mock_ms": {"median": round(sorted(mocked)[count // 2] * 1000, 1), "total_s": round(sum(mocked), 1)},
        "simulated": {
            "cpu_seconds": sum(item["cpu_seconds"] for item in usage),
            "peak_memory_bytes": max(item["memory_bytes"] for item in usage),
        },
        "recovery_ms": {
            "nothing_open": round(sorted(idle)[1] * 1000), "one_task_interrupted": round(sorted(broken)[1] * 1000)},
        "records_bytes": size,
    }


def destroyed_by_nobody(workspace: Any) -> Any:
    raise _Killed


if __name__ == "__main__":
    print(json.dumps(measure(int(sys.argv[1]) if len(sys.argv) > 1 else 100), indent=2))
