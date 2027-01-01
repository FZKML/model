"""One task through broker, worker, parser and patch checks, and every way it can break (#145).

The worker is a mock and all input is synthetic. This shows that the parts fit together. It shows
nothing about isolation.
"""

import socket
import tempfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from broker_support import NEXT, REPOSITORY, ceiling
from fzkml_common import ContractError
from parsing_support import TEXT, ParsingWorld, stored, zipped
from patch_support import FIXED
from patches import pull_request, replay
from pipeline_support import EDIT, PipelineWorld, Prepared, states
from source_support import identity
from support import ContractTest, copy, digest, note
from task_pipeline import Pipeline, Task
from trust_support import T1

ALL = ["REQUESTED", "GRANTED", "STARTED", "COLLECTED", "COLLECTED", "DESTROYED"]


class Killed(BaseException):
    """The process is gone. Nothing may catch this."""


class Tasks(ContractTest):
    def setUp(self) -> None:
        self.world = PipelineWorld()
        self.addCleanup(self.world.close)
        # Any connection would be a real one.
        blocked = mock.patch.object(socket.socket, "connect", side_effect=AssertionError("external call"))
        blocked.start()
        self.addCleanup(blocked.stop)

    def failed(self, reason: str, result: Any) -> dict[str, Any]:
        payload: dict[str, Any] = result.record["payload"]
        self.assertEqual((payload["state"], payload["outcome"], payload["reason"]), ("DESTROYED", "failed", reason))
        self.assertIsNone(result.document)
        self.assertEqual(self.world.left_over(), [])
        self.assertEqual(result.record["envelope"]["decision"]["outcome"], "FAIL")
        return payload


class Working(Tasks):
    def test_every_step_is_recorded_and_bound(self) -> None:
        prepared = Prepared(self.world).grant()
        result = prepared.run()
        payload = result.record["payload"]
        self.assertTrue(result.succeeded)
        self.assertEqual(states(self.world), ALL)
        self.assertEqual(result.record["envelope"]["decision"]["outcome"], "NO_DECISION")
        worker = self.world.store.records.get(payload["worker_run"])["payload"]
        self.assertEqual([worker[name] for name in ("job", "decision", "settings", "boundary", "state")],
                         [payload["job"], prepared.decision["envelope"]["digest"], payload["settings"], "mock", "SUCCEEDED"])
        parsed = self.world.store.records.get(payload["parser_run"])["payload"]
        self.assertEqual(parsed["worker"]["run"], payload["worker_run"])
        self.assertEqual(result.document["envelope"]["subject"]["digest"], payload["document"])
        self.assertEqual(payload["source"]["digest"], prepared.task.request["payload"]["source"]["digest"])
        self.assertEqual(self.world.left_over(), [])
        # The real repository was not touched.
        self.assertEqual(self.world.heads[REPOSITORY], self.world.base)

    def test_asking_again_does_nothing_twice(self) -> None:
        prepared = Prepared(self.world)
        first, job = self.world.pipeline.request(prepared.task)
        self.assertEqual(self.world.pipeline.request(prepared.task), (first, job))
        prepared.grant()
        granted = self.world.pipeline.grant(prepared.task, prepared.decision)
        self.assertEqual(granted["payload"]["state"], "GRANTED")
        done = prepared.run()
        calls = list(self.world.backend.calls)
        again = prepared.run()
        self.assertEqual((again.record, again.document), (done.record, None))
        self.assertEqual((self.world.backend.calls, prepared.reads), (calls, 1))
        self.assertEqual(states(self.world), ALL)

    def test_preflight_captures_the_edit_bound_to_the_grant(self) -> None:
        edit = dict(EDIT)
        prepared = Prepared(self.world, edit=edit).grant()

        def read() -> bytes:
            edit["src/sum.py"] = b"# different synthetic proposal\n"
            return prepared.read()

        result = prepared.run(read)
        self.assertTrue(result.succeeded)
        reference = Prepared(self.world, b"Another source.\n").grant().run()
        self.assertTrue(reference.succeeded)
        self.assertEqual(result.record["payload"]["change"], reference.record["payload"]["change"])

    def test_a_whole_repair(self) -> None:
        """Read the report, try the fix, test it, propose it, have it approved and write it up."""
        world = self.world
        tried = Prepared(world, b"add(1, 2) returns -1.\n").grant().run().record["payload"]["change"]
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        proposal, diff = world.submit(worktree)
        self.assertEqual((proposal["payload"]["status"], proposal["payload"]["diff"]["digest"]), ("PROPOSED", tried["digest"]))
        world.repairs.approved(proposal, world.approve("accept_patch", world.repairs.resource(proposal)), T1)
        self.assertIn("Refs #20", pull_request(proposal, 20)["body"])
        replay(world.source, world.base, diff, {name: tried[key] for name, key in (
            ("diff", "digest"), ("new_tree", "new_tree"), ("base_tree", "base_tree"))})
        world.repairs.abandon(worktree, world.speak("writer", "task.order", {
            "lease": worktree.lease_id, "action": "release"}), T1)
        # The mock test runs had leases of their own.
        for run in world.store.records.history("worker.run"):
            world.end(run["payload"]["lease"])
        self.assertEqual(world.left_over(), [])

    def test_two_tasks_side_by_side(self) -> None:
        """Different paths both go on. The same paths have one writer at a time."""
        world = self.world
        first = Prepared(world)
        second = Prepared(world, b"Other text.\n", {"docs/more.txt": b"more\n"}, "second", ("docs",), task="synthetic:task:2")
        overlapping = world.acquire("second", write=True, paths=["src/sum.py"], base_sha=world.base, task="synthetic:task:3")
        self.assertEqual((overlapping.allowed, overlapping.reason), (False, "writer_conflict"))
        first.grant()
        second.grant()
        self.assertTrue(second.run().succeeded)
        self.assertTrue(first.run().succeeded)
        # The paths are free again at once.
        third = Prepared(world, b"Third text.\n", who="second", task="synthetic:task:3")
        self.assertTrue(third.grant().run().succeeded)
        self.assertEqual(world.left_over(), [])

    def test_many_in_a_row(self) -> None:
        for number in range(5):
            self.assertTrue(Prepared(self.world, b"Text %d.\n" % number).grant().run().succeeded)
            self.assertEqual(self.world.left_over(), [])


class Refused(Tasks):
    def test_real_input_and_real_workers_before_anything_is_read(self) -> None:
        world = self.world
        real = world.add(identity(
            "acquired_artifact", {"name": "real", "artifact_class": "other"}, "r1", TEXT, ecosystem="web"))
        prepared = Prepared(world, source=real)
        self.refused("isolation_required", world.pipeline.request, prepared.task)
        self.refused("isolation_required", world.pipeline.run, prepared.task, prepared.read, decision=note(),
                     crossing=(None, None), rights=note(), release=None)
        fine = Prepared(world, b"Fine.\n", paths=("docs",)).grant()
        world.backend.boundary = "microvm"
        self.refused("execution_disabled", fine.run)
        self.refused("execution_disabled", world.pipeline.request, fine.task)
        self.assertEqual((prepared.reads, fine.reads, world.backend.calls), (0, 0, []))

    def test_an_image_that_may_not_run(self) -> None:
        world = self.world
        prepared = Prepared(world)
        for code, image in (
            ("image_expired", world.image(expires_at=T1)), ("image_negative", world.speak(
                "images", "worker.image", world.image()["record"]["payload"], "image_signer", outcome="DENY")),
            ("schema_violation", {}),
        ):
            with self.subTest(code):
                self.refused(code, world.pipeline.request, replace(prepared.task, image=image))
        self.assertEqual(states(world), [])

    def test_an_image_that_ran_out_after_the_grant(self) -> None:
        world = self.world
        prepared = Prepared(world)
        prepared.task = replace(prepared.task, image=world.image(expires_at="2030-01-01T00:01:10Z"))
        prepared.grant()
        world.pass_time(20)
        result = prepared.run()
        self.assertEqual((result.succeeded, result.record["payload"]["reason"]), (False, "image_expired"))
        self.assertEqual(world.left_over(), [])

    def test_the_lease_must_allow_both_parts(self) -> None:
        for options in ({"operations": ["run_worker"]}, {"operations": ["propose_patch"], "worker_profile": None}):
            prepared = Prepared(self.world, **options)
            self.refused("operation_not_allowed", self.world.pipeline.request, prepared.task)
            self.world.end(prepared.lease)
        reader = Prepared(self.world, write=False, operations=["run_worker"])
        self.refused("operation_not_allowed", self.world.pipeline.request, reader.task)

    def test_one_task_for_each_lease(self) -> None:
        prepared = Prepared(self.world).grant()
        other = Task(prepared.task.request, prepared.task.image, prepared.lease, {"src/sum.py": b""})
        self.refused("lease_in_use", self.world.pipeline.request, other)
        self.refused("unknown_task", self.world.pipeline.grant, other, prepared.decision)

    def test_only_the_brokers_decision_for_this_job(self) -> None:
        world = self.world
        prepared = Prepared(world)
        _, job = world.pipeline.request(prepared.task)
        grant = world.pipeline.grant
        self.refused("not_granted", world.pipeline.run, prepared.task, prepared.read, decision=note(),
                     crossing=(None, None), rights=note(), release=prepared.release())

        def ask(lease: str, who: str, subject: str, **more: Any) -> Any:
            return world.act(lease, who, **{"operation": "run_worker", "paths": [], "subject": subject,
                                            "ceiling": ceiling(cpu_seconds=60, output_bytes=1 << 20), **more}).receipt

        wanted = job["envelope"]["digest"]
        elsewhere = world.pipeline_lease("docs", who="second", task="synthetic:task:2")
        self.refused("unknown_decision", grant, prepared.task, note())
        self.refused("resource_mismatch", grant, prepared.task, ask(prepared.lease, "writer", digest("9")))
        self.refused("holder_mismatch", grant, prepared.task, ask(elsewhere, "second", wanted))
        self.refused("decision_denied", grant, prepared.task, ask(prepared.lease, "second", wanted))
        first, second = (ask(prepared.lease, "writer", wanted) for _ in range(2))
        changed = copy(first)
        changed["payload"]["reserved"]["tokens"] = 1
        self.refused("unknown_decision", grant, prepared.task, changed)
        world.broker.ledger.append(note())
        self.refused("unknown_decision", grant, prepared.task, note())
        grant(prepared.task, first)
        self.refused("already_granted", grant, prepared.task, second)
        prepared.decision = second
        self.refused("resource_mismatch", prepared.run)
        self.assertEqual(world.backend.calls, [])

    def test_the_release_is_for_this_lease(self) -> None:
        prepared = Prepared(self.world).grant()
        cancel = self.world.speak("writer", "task.order", {"lease": prepared.lease, "action": "cancel"})
        other = self.world.speak("writer", "task.order", {"lease": "lease:" + "0" * 64, "action": "release"})
        outsider = self.world.speak("second", "task.order", {"lease": prepared.lease, "action": "release"})
        forged = copy(prepared.release())
        forged["auth"]["mac"] = "0" * len(forged["auth"]["mac"])
        for code, release in (
            ("holder_mismatch", cancel), ("holder_mismatch", other), ("holder_mismatch", outsider),
            ("schema_violation", None), ("unauthenticated", forged),
        ):
            self.refused(code, prepared.run, release=release)
            self.assertEqual((prepared.reads, self.world.backend.calls), (0, []))
            self.assertEqual(states(self.world), ["REQUESTED", "GRANTED"])
        self.assertTrue(prepared.run().succeeded)

    def test_archives(self) -> None:
        """A listing counts only if it can be compared with the source. Otherwise the whole task fails."""
        for number, (data, reason) in enumerate(((stored(), "all_checks_passed"), (zipped(), "listing_not_verifiable"))):
            prepared = Prepared(self.world, data)
            prepared.task = replace(prepared.task, request=self.world.request(prepared.source, "zip"))
            result = prepared.grant().run()
            self.assertEqual((result.succeeded, result.record["payload"]["reason"]), (not number, reason))
            self.assertEqual((result.document is None, self.world.left_over()), (bool(number), []))

    def test_parts_that_belong_to_different_stores(self) -> None:
        other = PipelineWorld()
        self.addCleanup(other.close)
        self.refused("different_stores", Pipeline, self.world.parsing, other.runner, other.repairs)
        self.refused("different_stores", Pipeline, other.parsing, self.world.runner, self.world.repairs)
        self.refused("different_stores", Pipeline, self.world.parsing, self.world.runner, other.repairs)


class Failing(Tasks):
    def test_an_expired_grant(self) -> None:
        prepared = Prepared(self.world).grant()
        options = prepared.options()
        self.world.time = "2030-01-01T00:06:00Z"
        self.failed("capability_expired", prepared.run(**options))
        short = PipelineWorld()
        self.addCleanup(short.close)
        self.world = short
        late = Prepared(short, expires_at="2030-01-01T00:02:00Z").grant()
        short.time = "2030-01-01T00:02:30Z"
        self.failed("lease_expired", late.run())

    def test_a_cancelled_lease_and_a_moved_base(self) -> None:
        prepared = Prepared(self.world).grant()
        self.world.end(prepared.lease)
        self.failed("lease_ended", prepared.run())
        moved = Prepared(self.world, b"Second.\n", who="second").grant()
        self.world.heads[REPOSITORY] = NEXT
        self.failed("stale_base", moved.run())

    def test_other_bytes_than_asked_for(self) -> None:
        self.failed("input_mismatch", Prepared(self.world).grant().run(lambda: TEXT + b" "))

        def unreadable() -> bytes:
            raise OSError

        self.failed("pipeline_failed", Prepared(self.world, b"Other.\n").grant().run(unreadable))
        self.assertEqual(self.world.backend.calls, [])

    def test_edits_that_do_not_belong(self) -> None:
        for number, (reason, edit) in enumerate((
            ("path_escape", {"docs/other.md": b"x"}), ("path_escape", {"src/sum.py": FIXED, "tests/new.py": b"x"}),
            ("path_escape", {"src/../docs/a.md": b"x"}), ("path_escape", {"/etc/passwd": b"x"}),
            ("empty_patch", {"src/sum.py": b"def add(a, b):\n    return a - b\n"}),
            ("edit_does_not_fit", {"src/sum.py/inner": b"x"}), ("edit_does_not_fit", {"src/missing.py": None}),
            ("implicit_change", {"src/noise.log": b"ignored by git"}), ("path_escape", {"docs/noise.log": b"never written"}),
        )):
            with self.subTest(edit):
                prepared = Prepared(self.world, b"Text %d.\n" % number, edit).grant()
                payload = self.failed(reason, prepared.run())
                self.assertIsNone(payload["change"])
                self.assertEqual(payload["document"] is None, reason == "path_escape")
                self.assertEqual(prepared.reads, 0 if reason == "path_escape" else 1)

    def test_preflight_leaves_protected_paths_unopened(self) -> None:
        prepared = Prepared(self.world, edit={".github/workflows/checks.yml": b"name: synthetic\n"}, paths=(".github",))
        payload = self.failed("protected_path", prepared.grant().run())
        self.assertEqual((prepared.reads, self.world.backend.calls), (0, []))
        self.assertEqual((payload["document"], payload["change"]), (None, None))
        self.assertEqual(self.world.store.records.history("repair.worktree"), [])

    def test_a_quarantined_document(self) -> None:
        def lie(path: Path, step: Any) -> None:
            path.write_bytes(b"{")

        self.world.parse_in_worker(lie)
        payload = self.failed("malformed_json", Prepared(self.world).grant().run())
        self.assertEqual((payload["document"], payload["change"]), (None, None))
        self.assertIsNotNone(payload["parser_run"])
        self.assertEqual(self.world.store.records.history("repair.worktree"), [])
        self.world.parse_in_worker()
        self.failed("quarantined", Prepared(self.world, TEXT).grant().run())

    def test_time_and_resources_run_out(self) -> None:
        def slow(path: Path, step: Any) -> None:
            self.world.pass_time(41)
            step()

        self.world.parse_in_worker(slow)
        payload = self.failed("time_exceeded", Prepared(self.world).grant().run())
        self.assertEqual(self.world.store.records.get(payload["worker_run"])["payload"]["state"], "TIMED_OUT")
        self.world.time = T1
        self.world.parse_in_worker()
        self.world.backend.usage["pids"] = 5
        self.failed("limit_exceeded", Prepared(self.world, b"Hungry.\n").grant().run())
        # The broker reserves before anything runs, so a budget that is too small never starts a worker.
        small = Prepared(self.world, b"Poor.\n", who="second", budget={**ceiling(), "actions": 5})
        with self.assertRaises(ContractError) as caught:
            small.grant()
        self.assertEqual(caught.exception.code, "decision_denied")

    def test_cancelled_while_collecting(self) -> None:
        prepared = Prepared(self.world).grant()

        def cancel(path: Path, step: Any) -> None:
            self.world.end(prepared.lease)
            step()

        self.world.parse_in_worker(cancel)
        payload = self.failed("lease_ended", prepared.run())
        self.assertEqual(self.world.store.records.get(payload["worker_run"])["payload"]["state"], "CANCELLED")

    def test_evidence_that_belongs_to_another_task(self) -> None:
        world = self.world
        parse, get = world.parsing.parse, world.store.records.get
        other = world.document(b"Another document.\n")
        elsewhere = world.parsing.parse(
            world.request(other), b"Another document.\n", crossing=ParsingWorld.permit(world, world.request(other), 59),
            rights=world.rights(other), now=T1)

        def about_the_worker(**changes: Any) -> Any:
            def found(name: str) -> Any:
                record = get(name)
                if record and record["envelope"]["kind"] == "worker.run":
                    return {**record, "payload": {**record["payload"], **changes}} if changes else None
                return record
            return lambda outcome: (outcome, found)

        def another_boundary(outcome: Any) -> Any:
            run = copy(outcome.run)
            run["payload"]["worker"]["boundary"] = "microvm"
            return replace(outcome, run=run), get

        for number, change in enumerate((
            about_the_worker(decision=digest("9")), about_the_worker(job=digest("9")), about_the_worker(settings=digest("9")),
            about_the_worker(), another_boundary, lambda outcome: (replace(outcome, document=elsewhere.document), get),
        )):
            with self.subTest(number):
                lookup = get

                def swapped(*given: Any, change: Any = change, **options: Any) -> Any:
                    nonlocal lookup
                    outcome, lookup = change(parse(*given, **options))
                    return outcome

                prepared = Prepared(world, b"Text %d.\n" % number).grant()
                with mock.patch.object(world.parsing, "parse", swapped), \
                        mock.patch.object(world.store.records, "get", lambda name: lookup(name)):
                    result = prepared.run()
                self.failed("evidence_mismatch", result)

    def test_a_worker_that_does_not_go_away(self) -> None:
        """The task stays open and its lease is over, until someone has cleaned up."""
        world = self.world
        prepared = Prepared(world).grant()
        world.backend.clean = False
        self.refused("teardown_failed", prepared.run)
        self.assertEqual(states(world)[-1], "COLLECTED")
        self.refused("teardown_failed", world.pipeline.recover, {})
        self.refused("interrupted", prepared.run)
        world.backend.clean = True
        self.assertEqual(len(world.pipeline.recover({})), 1)
        self.failed("interrupted", world.pipeline.run(
            prepared.task, prepared.read, decision=prepared.decision, crossing=(None, None), rights=note(), release=None))

    def test_a_copy_that_cannot_be_deleted(self) -> None:
        world = self.world
        prepared = Prepared(world).grant()
        with mock.patch.object(world.repairs.workspaces, "remove", side_effect=OSError):
            self.refused("cleanup_failed", prepared.run)
            self.refused("cleanup_failed", world.pipeline.recover, {})
        self.assertEqual(len(world.pipeline.recover({})), 1)
        self.assertEqual(world.left_over(), [])

    def test_recovery_does_not_leave_a_lease(self) -> None:
        world = self.world
        prepared = Prepared(world).grant()
        with mock.patch.object(world.parsing, "parse", side_effect=Killed), self.assertRaises(Killed):
            prepared.run()
        self.refused("lease_still_held", world.pipeline.recover, {})
        other = world.speak("writer", "task.order", {"lease": "lease:" + "0" * 64, "action": "release"})
        self.refused("holder_mismatch", world.pipeline.recover, {prepared.lease: other})
        self.assertEqual(len(world.pipeline.recover({prepared.lease: prepared.release()})), 1)
        self.assertEqual(world.left_over(), [])


class Interrupted(Tasks):
    def world_on_disk(self) -> Callable[[], PipelineWorld]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        name = directory.name

        def start() -> PipelineWorld:
            world = PipelineWorld(f"{name}/store", f"{name}/ledger", name)
            self.addCleanup(world.close)
            return world

        return start

    def kill_at(self, step: int) -> str | None:
        """Kill the process when it writes its ``step``-th record, restart it, recover and try again."""
        start = self.world_on_disk()
        world = start()
        prepared = Prepared(world).grant()
        options = prepared.options()
        append, seen, killed = world.store.records.append, 0, []

        def dying(record: Any) -> Any:
            nonlocal seen
            seen += 1
            if seen >= step:
                killed.append(record["envelope"]["kind"])
                raise Killed
            return append(record)

        def cleanup(real: Callable[..., Any]) -> Callable[..., Any]:
            """A dead process cleans up nothing either."""
            def call(*arguments: Any) -> Any:
                if killed:
                    raise Killed
                return real(*arguments)
            return call

        with mock.patch.object(world.store.records, "append", dying), \
                mock.patch.object(world.runner, "_destroy", cleanup(world.runner._destroy)), \
                mock.patch.object(world.repairs, "close", cleanup(world.repairs.close)):
            try:
                self.assertTrue(prepared.run(**options).succeeded)
            except Killed:
                pass
        kept = world.time, world.serial, world.documents
        world.close()
        if not killed:
            return None

        world = self.world = start()
        world.time, world.serial, world.documents = kept
        closed = world.pipeline.recover({prepared.lease: options["release"]})
        head = world.store.records.history("pipeline.task")[-1]["payload"]
        if closed:
            self.assertEqual((head["state"], head["outcome"], head["reason"]), ("DESTROYED", "failed", "interrupted"))
        else:  # killed before the start was written, so nothing had happened yet
            self.assertEqual(head["state"], "GRANTED")
            world.broker.order(options["release"], world.time)
        self.assertEqual(world.left_over(), [])
        self.assertEqual(world.pipeline.recover({}), [])
        # Someone else can do the work on the same paths now.
        again = Prepared(world, b"Again.\n", None, "second")
        self.assertTrue(again.grant().run().succeeded)
        self.assertEqual(world.left_over(), [])
        return str(killed[0])

    def test_killed_at_every_durable_step(self) -> None:
        kinds: list[str | None] = []
        while not kinds or kinds[-1]:
            kinds.append(self.kill_at(len(kinds) + 1))
        self.assertGreater(len(kinds), 10)
        self.assertGreaterEqual(set(kinds), {
            "pipeline.task", "worker.run", "parser.run", "repair.worktree", "task.settlement", "task.lease"})
