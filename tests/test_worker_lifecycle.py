"""Identity, teardown report, handing back to the broker, and a kill at every step (#21)."""

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from support import copy, digest, reseal
from trust_support import T1
from worker import Destroyed, Runner, Started, check_host
from worker_support import IMAGE, SMALL, SOURCE, MockBackend, WorkerWorld, report

from test_worker import Worker


class Identity(Worker):
    def test_every_run_names_its_own_worker(self) -> None:
        first, second = (self.world.go().record["payload"]["worker"] for _ in range(2))
        self.assertRegex(first, r"\A[0-9a-f]{32}\Z")
        self.assertNotEqual(first, second)

    def test_a_used_worker_is_refused_even_after_a_failure(self) -> None:
        same = "a" * 32
        make = self.backend.start
        with mock.patch.object(self.backend, "start", lambda *args: Started(same, make(*args).settings)):
            self.backend.code = 1
            self.ends("FAILED", "nonzero_exit")
            self.backend.code = 0
            self.ends("REFUSED", "worker_reused")

    def test_an_unidentified_worker_never_runs(self) -> None:
        settings: dict[str, Any] = {}
        for answer in (Started("", settings), Started("A" * 32, settings), Started("a" * 32 + "\n", settings),
                       Started(None, settings), {"boundary": "mock"}, None):  # type: ignore[arg-type]
            with self.subTest(answer), mock.patch.object(self.backend, "start", lambda *_, answer=answer: answer):
                self.ends("REFUSED", "worker_unidentified")
        self.assertNotIn("run", self.backend.calls)


class Residue(Worker):
    def test_clean_means_four_zeros(self) -> None:
        self.assertEqual(
            self.world.go().record["payload"]["residue"], {"processes": 0, "mounts": 0, "devices": 0, "disks": 0}
        )

    def test_anything_else_blocks_the_runner(self) -> None:
        one = [Destroyed(*(int(place == number) for place in range(4))) for number in range(4)]
        vague = [True, None, Destroyed(False, 0, 0, 0), Destroyed(-1, 0, 0, 0), Destroyed(0, 0, 0, None)]  # type: ignore[arg-type]
        for answer in (*one, *vague):
            with self.subTest(answer):
                world = WorkerWorld()
                self.addCleanup(world.close)
                with mock.patch.object(world.backend, "destroy", lambda _, answer=answer: answer):
                    outcome = world.go()
                    self.assertEqual((outcome.reason, dict(outcome.outputs)), ("teardown_failed", {}))
                    self.assertEqual(outcome.record["payload"]["residue"] is None, answer in vague)
                    self.refused("teardown_failed", world.runner.recover)
                self.assertEqual(len(world.runner.recover()), 1)
                self.assertEqual(world.go().state, "SUCCEEDED")


class HandingBack(Worker):
    """The broker hears that a run is over, and only then lets someone else write to its paths."""

    def writer(self) -> str:
        return self.world.lease(write=True, operations=["run_worker", "propose_patch"], worker_profile="testing")

    def settlements(self) -> list[dict[str, Any]]:
        return [item["payload"] for item in self.world.store.records.history("task.settlement")]

    def test_each_ending_is_reported_with_its_use(self) -> None:
        def stop(change: Callable[[], object]) -> Callable[..., None]:
            def script(workspace: Path, step: Callable[[], None]) -> None:
                report(workspace, step)
                change()
                step()
            return script

        def fail(*_: object) -> None:
            raise OSError

        for outcome, script, used in (
            ("completed", report, True), ("failed", fail, False),
            ("cancelled", stop(lambda: self.world.pass_time(SMALL["wall_seconds"] + 1)), False),
        ):
            with self.subTest(outcome):
                self.world.time = T1
                self.backend.script = script
                self.world.go()
                last = self.settlements()[-1]
                self.assertEqual((last["outcome"], last["used"] is not None, last["permission"]), (outcome, used, "in_force"))
        self.assertGreater(self.settlements()[0]["used"]["output_bytes"], 0)

    def test_a_failed_teardown_keeps_the_paths_closed(self) -> None:
        lease = self.writer()
        self.backend.clean = False
        job = self.world.job()
        self.world.go(job, decision=self.world.decide(job, lease))
        self.world.end(lease)
        self.assertEqual(self.world.acquire("second", write=True).reason, "writer_draining")
        self.backend.clean = True
        self.world.runner.recover()
        self.assertEqual(self.settlements()[-1]["outcome"], "failed")
        self.assertTrue(self.world.acquire("second", write=True).allowed)

    def test_a_silent_backend_is_stopped_at_its_next_step(self) -> None:
        job = self.world.job(limits={**SMALL, "wall_seconds": 300})

        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            self.world.pass_time(121)
            step()

        self.backend.script = script
        self.ends("TIMED_OUT", "executor_stalled", job=job)

    def test_limits_of_one_run(self) -> None:
        for limits, reason in (
            ({"memory_bytes": SMALL["memory_bytes"], "wall_seconds": SMALL["wall_seconds"]}, "output_accepted"),
            ({"memory_bytes": SMALL["memory_bytes"] - 1, "wall_seconds": 60}, "exceeds_grant"),
            ({"memory_bytes": SMALL["memory_bytes"], "wall_seconds": 59}, "exceeds_grant"),
        ):
            with self.subTest(limits):
                lease = self.world.lease(
                    operations=["run_worker"], worker_profile="testing", schema_version="1.1.0", per_run=limits)
                job = self.world.job()
                self.assertEqual(self.world.go(job, decision=self.world.decide(job, lease)).reason, reason)


def _points() -> list[tuple[str, str, int]]:
    """Every place where the process can die: before and after each lasting step."""
    steps = [
        ("runner", "_write", 0), ("runner", "_prepare", 0), ("backend", "start", 0), ("runner", "_write", 1),
        ("backend", "run", 0), ("runner", "_collect", 0), ("backend", "destroy", 0), ("workspaces", "remove", 0),
        ("runner", "_write", 2), ("runner", "_settle", 0),
    ]
    return [(owner, name, 2 * call + after) for owner, name, call in steps for after in (0, 1)]


class KilledAnywhere(Worker):
    def test_recovery_after_a_kill_at_every_step(self) -> None:
        """A real process ends without any clean-up, and a new one takes over its files."""
        for owner, name, moment in _points():
            with self.subTest((owner, name, moment)), tempfile.TemporaryDirectory() as directory:
                paths = (f"{directory}/store", f"{directory}/ledger", directory)
                self.killed(self.work, paths, owner, name, moment)
                world = WorkerWorld(*paths)
                try:
                    self.after(world)
                finally:
                    world.close()

    def test_recovery_that_is_killed_as_well(self) -> None:
        """Three processes: one dies in the middle of a run, one while cleaning up, and the third must finish."""
        steps = [("backend", "destroy"), ("workspaces", "remove"), ("runner", "_write"), ("runner", "_settle")]
        starts = [("backend", "run", 0), ("runner", "_write", 0)]  # with a worker, and before any record
        points = [(starts[0], (*step, after)) for step in steps for after in (0, 1)]
        points += [(starts[1], ("runner", "_never_began", after)) for after in (0, 1)]
        for first, second in points:
            with self.subTest((first, second)), tempfile.TemporaryDirectory() as directory:
                paths = (f"{directory}/store", f"{directory}/ledger", directory)
                self.killed(self.work, paths, *first)
                self.killed(lambda world: world.runner.recover(), paths, *second)
                world = WorkerWorld(*paths)
                try:
                    self.after(world)
                finally:
                    world.close()

    def killed(self, act: Callable[[WorkerWorld], object], paths: tuple[str, ...], *point: Any) -> None:
        child = os.fork()
        if child == 0:
            try:
                world = WorkerWorld(*paths)
                self.arm(world, *point)
                act(world)
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 7)

    @staticmethod
    def arm(world: WorkerWorld, owner: str, name: str, moment: int) -> None:
        target: Any = {"runner": world.runner, "backend": world.backend, "workspaces": world.runner.workspaces}[owner]
        original, passed = getattr(target, name), []

        def wrapped(*args: Any) -> Any:
            def here() -> None:
                passed.append(1)
                if len(passed) == moment + 1:
                    os._exit(7)

            here()
            value = original(*args)
            here()
            return value

        setattr(target, name, wrapped)

    @staticmethod
    def work(world: WorkerWorld) -> None:
        lease = world.lease(write=True, operations=["run_worker"], worker_profile="testing")
        job = world.job()
        world.go(job, decision=world.decide(job, lease))

    def after(self, world: WorkerWorld) -> None:
        world.serial = 100
        lease = world.store.records.history("task.lease")[0]["envelope"]["subject"]["id"]
        world.end(lease)
        finished = bool(world.store.records.history("task.settlement"))
        # Until someone made sure that the worker is gone, nobody else may write.
        self.assertEqual(world.acquire("second", write=True).reason, "lease_granted" if finished else "writer_draining")
        world.runner.recover()
        self.assertEqual(world.runner.recover(), [])
        self.assertEqual(world.runner.workspaces.leftovers(), [])
        # From the records, not from the runner's own list.
        latest = {run["envelope"]["subject"]["id"]: run for run in world.store.records.history("worker.run")}
        self.assertTrue(all(run["payload"]["teardown"] == "CLEAN" for run in latest.values()))
        self.assertEqual(world.runner._unfinished(), [])
        if not finished:
            self.assertEqual(world.acquire("second", write=True).reason, "lease_granted")
        self.assertEqual(world.broker.unfinished("run_worker"), [])
        self.assertEqual(world.go().state, "SUCCEEDED")


class Slot(Worker):
    """One runner, one directory, one job at a time."""

    def go(self, decision: Any) -> Any:
        return self.world.go(self.job, decision=decision)

    def setUp(self) -> None:
        super().setUp()
        self.job = self.world.job()
        self.decision = self.world.decide(self.job)

    def test_a_dirty_slot_does_not_cost_the_decision(self) -> None:
        runner = self.world.runner
        stray = runner.workspaces.create("stray")
        self.refused("slot_unclean", self.go, self.decision)
        runner.workspaces.remove(stray)
        with mock.patch.object(runner, "_open_runs", return_value=[{}]):
            self.refused("slot_unclean", self.go, self.decision)
        self.assertEqual(self.go(self.decision).state, "SUCCEEDED")

    def test_a_run_opened_elsewhere_in_the_meantime(self) -> None:
        with mock.patch.object(self.world.runner, "_open_runs", side_effect=[[], [{}]]):
            self.refused("slot_unclean", self.go, self.decision)
        self.assertEqual(self.backend.calls, [])
        # The decision is spent, and nothing ran. That must not close any path for ever.
        self.assertEqual(self.world.broker.unfinished("run_worker"), [])

    def test_a_run_that_cannot_be_recorded(self) -> None:
        """A full disk, for example. Without a record nothing may start, and nothing stays taken."""
        append = self.world.store.records.append

        def full(record: Any) -> Any:
            if record["envelope"]["kind"] == "worker.run":
                raise OSError
            return append(record)

        with mock.patch.object(self.world.store.records, "append", full), self.assertRaises(OSError):
            self.go(self.decision)
        self.assertEqual((self.backend.calls, self.world.broker.unfinished("run_worker")), ([], []))
        self.assertEqual(self.world.go().state, "SUCCEEDED")

    def test_only_the_current_directory_recovers(self) -> None:
        old = self.world.runner
        Runner(self.world.broker, self.backend, self.world.directory.parent / "elsewhere", lambda: T1)
        self.refused("directory_changed", old.recover)

    def test_the_list_of_unfinished_runs(self) -> None:
        db = self.world.store.db

        def listed() -> int:
            return int(db.execute("SELECT count(*) FROM worker_unfinished").fetchone()[0])

        self.backend.clean = False
        self.go(self.decision)
        self.assertEqual(listed(), 1)
        # A store from before the list existed: the runs themselves still say what is open.
        db.execute("DROP TABLE worker_unfinished")
        runner = self.world.make_runner()
        self.assertEqual(listed(), 1)
        self.refused("slot_unclean", runner.run, self.job, self.world.image(), {"source.txt": SOURCE}, self.decision)
        self.backend.clean = True
        self.assertEqual(len(runner.recover()), 1)
        self.assertEqual((listed(), runner.recover()), (0, []))

    def test_a_long_history_is_not_read_again(self) -> None:
        self.go(self.decision)
        with mock.patch.object(self.world.store.records, "history", side_effect=AssertionError):
            self.assertEqual(self.world.go().state, "SUCCEEDED")

    def test_a_file_with_another_name(self) -> None:
        def rename(workspace: Path, step: Callable[[], None]) -> None:
            (workspace / "output" / "other.json").write_bytes(b"{}")

        self.backend.script = rename
        self.assertEqual(self.go(self.decision).reason, "unexpected_output")


class Containment(Worker):
    """Is it still the measured host? No such host exists, and the runner would ignore the answer."""

    def check(self, host: Any = None, **changes: Any) -> Any:
        host = host or self.world.host()
        observed = {item["name"]: item["digest"] for item in host["payload"].get("components", ())}
        return check_host(self.world.broker, host, **{
            "observed": observed, "profile": "testing", "image": IMAGE, **changes})

    def test_only_exactly_this_host(self) -> None:
        host = self.world.host()
        self.assertEqual(self.check(), {"id": "synthetic:host", "digest": host["envelope"]["digest"]})
        observed = {item["name"]: item["digest"] for item in host["payload"]["components"]}
        without = {name: value for name, value in observed.items() if name != "firmware"}
        for code, options in (
            ("host_changed", {"observed": {**observed, "kernel": digest("f")}}),
            ("host_changed", {"observed": without}),
            ("host_changed", {"observed": {**observed, "extra": digest("f")}}),
            ("unknown_profile", {"profile": "compilation"}), ("image_mismatch", {"image": digest("8")}),
            ("unknown_profile", {"profile": "nothing"}),
            ("boundary_too_weak", {"host": self.world.host(boundary="container")}),
            ("boundary_too_weak", {"host": self.world.host(boundary="mock")}),
            ("wrong_record_kind", {"host": self.world.job()}),
        ):
            with self.subTest((code, sorted(options))):
                self.refused(code, self.check, **options)

    def test_components_are_complete_and_named_once(self) -> None:
        host = copy(self.world.host())
        host["payload"]["components"][1]["name"] = "firmware"
        self.refused("duplicate_name", self.check, reseal(host))
        self.refused("schema_violation", self.world.host, components=host["payload"]["components"][:5])

    def test_revoking_any_part_ends_it(self) -> None:
        for item in (IMAGE, digest("3"), digest("e"), "synthetic:host"):
            with self.subTest(item):
                self.world = WorkerWorld()
                self.addCleanup(self.world.close)
                self.world.store.revoke(item)
                self.refused("revoked", self.check)

    def test_a_matching_host_still_enables_nothing(self) -> None:
        self.check()
        backend = MockBackend()
        backend.boundary = "microvm"
        self.refused("execution_disabled", Runner, self.world.broker, backend, self.world.directory, lambda: T1)
