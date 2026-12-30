"""Planned work from the plan to pull request text, and every way it can break (#145).

Workers are mocks and all repositories are synthetic and disposable. Nothing is pushed or opened.
"""

import hashlib
import re
import tempfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from broker_support import NEXT, REPOSITORY
from fzkml_common import ContractError
from patch_support import FIXED, make_repository, run_git
from patches import replay
from pipeline_support import PipelineWorld, Prepared, Proposal, states
from support import ContractTest, note, reseal
from trust_support import T1

from test_patch_kinds import CLEANER, FEATURE
from test_patch_lifecycle import BAD, BASE_TEST, FILES, GOOD, MORE_TEST
from test_task_pipeline import Killed, Tasks

KIND = "pipeline.proposal"
ALL = ["STARTED", "CAPTURED", "SUBMITTED", "SUBMITTED", "DESTROYED"]
FIX: dict[str, bytes | None] = {"src/sum.py": FIXED}
DOCS: dict[str, bytes | None] = {"docs/guide.md": b"# Better\n"}
NEXT_DEPENDENCY: dict[str, bytes | None] = {"requirements.txt": b"synthetic==2\n"}


def snapshot(directory: Path) -> dict[str, str]:
    """Every file below ``directory`` with its digest, and every link with its target."""
    return {
        str(path.relative_to(directory)): f"-> {path.readlink()}" if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*")) if path.is_symlink() or path.is_file()
    }


class Proposals(Tasks):
    def setUp(self) -> None:
        super().setUp()
        self.world.close()
        self.world = PipelineWorld(files=FILES)
        self.addCleanup(self.world.close)

    def repair(self, **options: Any) -> Proposal:
        return Proposal(self.world, "repair", FIX, BAD, GOOD, **options)

    def broken(self, reason: str, proposal: Proposal, show: Any = None) -> dict[str, Any]:
        result = proposal.run(show)
        payload: dict[str, Any] = result.record["payload"]
        self.assertEqual((payload["state"], payload["outcome"], payload["reason"]), ("DESTROYED", "failed", reason))
        self.assertEqual((result.proposal, result.diff, result.text, payload["text"]), (None,) * 4)
        self.assertEqual(self.world.left_over(), [])
        self.nothing_open()
        self.free()
        return payload

    def nothing_open(self) -> None:
        """No proposal that a reviewer could still accept."""
        latest = {item["envelope"]["subject"]["id"]: item for item in self.world.store.records.history("repair.proposal")}
        self.assertEqual([item for item in latest.values() if item["payload"]["status"] == "PROPOSED"], [])

    def free(self) -> None:
        """The next writer gets the paths."""
        asked = self.world.acquire("second", self.world.time, write=True, paths=["src", "tests", "docs"], base_sha=self.world.base)
        self.assertTrue(asked.allowed, asked.reason)
        self.world.end(asked.lease["envelope"]["subject"]["id"], now=self.world.time)


class Lifecycles(Proposals):
    def finished(self, title: str, proposal: Proposal) -> str:
        world = self.world
        result = proposal.run()
        payload = result.record["payload"]
        self.assertTrue(result.succeeded, payload["reason"])
        self.assertEqual(states(world, KIND), ALL)
        self.assertEqual(result.record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual((payload["plan"], payload["proposal"]),
                         (proposal.plan["envelope"]["digest"], result.proposal["envelope"]["digest"]))
        self.assertEqual(result.text["title"], title)
        self.assertIn("Refs #145", result.text["body"])
        # The lease is over and a reviewer can still decide. Someone else gets the same trees from the diff.
        self.assertEqual(world.left_over(), [])
        world.repairs.approved(result.proposal, world.approve("accept_patch", world.repairs.resource(result.proposal)), T1)
        replay(world.source, world.base, result.diff, {
            "diff": payload["change"]["digest"], **{name: payload["change"][name] for name in ("base_tree", "new_tree")}})
        self.assertEqual(run_git(world.source, "rev-parse", "HEAD"), world.base)
        calls = len(world.backend.calls)
        again = proposal.run()
        self.assertEqual((again.record, again.proposal, len(world.backend.calls)), (result.record, None, calls))
        return str(result.text["body"])

    def test_bug_fix(self) -> None:
        self.finished("Repair test_add", self.repair())

    def test_test_driven_feature(self) -> None:
        proposal = Proposal(self.world, "feature", dict(FEATURE), {**BAD, "test_double": "error"}, {**BAD, "test_double": "passed"})
        self.finished("Add src/double.py and 1 more", proposal)
        assert proposal.captured is not None
        # The first run had the new tests and the old code.
        self.assertNotIn(proposal.captured.before, (proposal.captured.change.base_tree, proposal.captured.after))

    def test_a_repair_that_extends_a_test(self) -> None:
        proposal = Proposal(self.world, "repair", {**FIX, "tests/test_sum.py": MORE_TEST}, BAD, GOOD, GOOD)
        self.finished("Repair test_add", proposal)
        assert proposal.captured is not None
        self.assertIsNotNone(proposal.captured.original)

    def test_refactoring(self) -> None:
        self.finished("Refactor src/sum.py", Proposal(self.world, "refactor", {"src/sum.py": CLEANER}, BAD, BAD))

    def test_documentation(self) -> None:
        body = self.finished("Document docs/guide.md", Proposal(self.world, "documentation", DOCS))
        self.assertIn("No test was run.", body)
        self.assertEqual(self.world.backend.calls, [])

    def test_dependency_change(self) -> None:
        self.finished("Update requirements.txt", Proposal(
            self.world, "dependency_update", NEXT_DEPENDENCY, BAD, BAD, reviewed=True))

    def test_from_the_report_to_the_text(self) -> None:
        """Parse a report in a worker, then propose the repair under a new lease."""
        self.assertTrue(Prepared(self.world, b"add(1, 2) returns -1.\n", FIX).grant().run().succeeded)
        self.finished("Repair test_add", self.repair())


class NotProposed(Proposals):
    def test_work_that_shows_nothing(self) -> None:
        world = self.world
        for reason, proposal in (
            ("failure_remains", lambda: Proposal(world, "repair", FIX, BAD, BAD)),
            ("failure_not_reproduced", lambda: Proposal(world, "repair", FIX, GOOD, GOOD)),
            ("behaviour_changed", lambda: Proposal(world, "refactor", {"src/sum.py": CLEANER}, BAD, GOOD)),
            ("dependency_not_reviewed", lambda: Proposal(world, "dependency_update", NEXT_DEPENDENCY, GOOD, GOOD)),
            ("old_tests_not_run", lambda: Proposal(world, "repair", {**FIX, "tests/test_sum.py": MORE_TEST}, BAD, GOOD)),
            ("tests_weakened", lambda: Proposal(world, "repair", {**FIX, "tests/test_sum.py": BASE_TEST.replace(
                b"self.assertEqual(add(1, 2), 3)", b"add(1, 2)")}, BAD, GOOD, GOOD)),
        ):
            with self.subTest(reason):
                payload = self.broken(reason, proposal())
                # The rejected attempt stays on record.
                self.assertEqual(world.store.records.get(payload["proposal"])["payload"]["status"], "REJECTED")

    def test_evidence_that_is_not_enough(self) -> None:
        world = self.world
        for reason, proposal in (
            ("evidence_does_not_fit_kind", lambda: Proposal(world, "repair", FIX)),
            ("evidence_does_not_fit_kind", lambda: Proposal(world, "documentation", DOCS, targets=["test_add"])),
            ("test_map_incomplete", lambda: Proposal(world, "repair", FIX, BAD, GOOD, test_map={})),
        ):
            with self.subTest(reason):
                self.assertIsNone(self.broken(reason, proposal())["proposal"])

    def test_work_that_is_not_the_planned_work(self) -> None:
        planned = {**FIX, "docs/guide.md": b""}
        self.broken("plan_incomplete", Proposal(self.world, "repair", FIX, BAD, GOOD, planned=planned))
        self.broken("outside_plan", Proposal(self.world, "repair", {**FIX, **DOCS}, BAD, GOOD, planned=FIX))

    def test_a_plan_that_does_not_count(self) -> None:
        world = self.world
        proposal = self.repair(paths=("src",))
        run = world.proposing.run
        plan = proposal.plan
        for code, other in (
            ("unknown_record", reseal({**plan, "payload": {**plan["payload"], "goal": "Another goal"}})),
            ("unknown_record", note()),
        ):
            with self.subTest(code), self.assertRaises(ContractError):
                run(replace(proposal.work, plan=other), proposal.show, proposal.release())
        other_task = Proposal(world, "documentation", DOCS, paths=("docs",), task="synthetic:task:2", who="second")
        self.refused("plan_mismatch", run, replace(proposal.work, plan=other_task.plan), proposal.show, proposal.release())
        self.assertEqual(world.store.records.count(KIND), 0)

    def test_one_piece_of_work_for_each_lease(self) -> None:
        world = self.world
        parsed = Prepared(world, edit=FIX)
        world.pipeline.request(parsed.task)
        proposal = Proposal(world, "repair", FIX, BAD, GOOD, paths=("tests",), who="second", task="synthetic:task:1")
        shared = replace(proposal.work, lease=parsed.lease)
        self.refused("lease_in_use", world.proposing.run, shared, proposal.show, parsed.release())
        self.refused("holder_mismatch", world.proposing.run, proposal.work, proposal.show, parsed.release())
        world.end(proposal.lease)
        reader = replace(proposal.work, lease=world.lease("second", base_sha=world.base))
        release = world.speak("second", "task.order", {"lease": reader.lease, "action": "release"})
        self.refused("operation_not_allowed", world.proposing.run, reader, proposal.show, release)

    def test_no_real_worker(self) -> None:
        proposal = self.repair()
        self.world.backend.boundary = "microvm"
        self.refused("execution_disabled", proposal.run)


class WriteScope(Proposals):
    """No edit reaches a path outside its lease, in the copy, in the repository or anywhere around them."""

    ESCAPES: tuple[dict[str, bytes | None], ...] = (
        {"docs/guide.md": b"x"}, {"docs/guide.md": None}, {"src/../docs/guide.md": b"x"}, {"../source/HEAD": b"x"},
        {"src/../../git/config": b"x"}, {"/etc/hostname": b"x"}, {"": b"x"}, {".": b"x"}, {"src//sum.py": b"x"},
        {"SRC/sum.py": b"x"}, {"srcs/a.py": b"x"}, {"src/a\\..\\b": b"x"}, {"src/a\0b": b"x"}, {"src/.git/config": b"x"},
        {".git/hooks/post-checkout": b"x"}, {".github/workflows/checks.yml": b"x"}, {**FIX, "tests/new.py": b"x"},
    )

    def around(self) -> dict[str, str]:
        return snapshot(self.world.directory.parent)

    def test_the_task_pipeline(self) -> None:
        for number, edit in enumerate(self.ESCAPES):
            with self.subTest(edit):
                prepared = Prepared(self.world, b"Text %d.\n" % number, edit, budget={
                    "actions": 5, "cpu_seconds": 60, "tokens": 0, "output_bytes": 4 << 20, "cost_microunits": 0}).grant()
                before = self.around()
                result = prepared.run()
                self.assertEqual((result.succeeded, result.document), (False, None))
                self.assertIn(result.record["payload"]["reason"], ("path_escape", "implicit_change"))
                self.assertEqual((self.around(), self.world.left_over()), (before, []))

    def test_proposals(self) -> None:
        for edit in self.ESCAPES:
            with self.subTest(edit):
                proposal = Proposal(self.world, "repair", edit, BAD, GOOD, planned=FIX, paths=("src",))
                before = self.around()
                payload = self.broken_scope(proposal)
                self.assertIsNone(payload["change"])
                self.assertEqual(self.around(), before)

    def broken_scope(self, proposal: Proposal) -> dict[str, Any]:
        result = proposal.run()
        payload: dict[str, Any] = result.record["payload"]
        self.assertEqual((result.succeeded, result.diff, self.world.left_over()), (False, None, []))
        self.assertIn(payload["reason"], ("path_escape", "implicit_change", "edit_does_not_fit"))
        return payload

    def test_a_link_in_the_repository(self) -> None:
        """A link inside the scope that leads out of it. In the copy it is a plain file with the target in it."""
        world = self.world
        outside = world.directory.parent / "outside"
        outside.mkdir()
        (outside / "kept").write_bytes(b"kept")
        for number, target in enumerate((str(outside), "../docs", "../../../../outside")):
            source = world.directory.parent / f"linked-{number}"
            world.base = world.heads[REPOSITORY] = make_repository(source, FILES, {"src/link": target})
            world.source = source
            world.repairs.sources = {REPOSITORY: source}
            edit: dict[str, bytes | None] = {"src/link/kept": b"changed"}
            payload = self.broken_scope(Proposal(world, "repair", edit, BAD, GOOD, planned=FIX, paths=("src",)))
            self.assertIsNone(payload["change"])
        self.assertEqual(snapshot(outside), {"kept": hashlib.sha256(b"kept").hexdigest()})

    def test_a_tool_that_writes_next_to_the_edit(self) -> None:
        """Whatever ran while the evidence was made, only the captured change can be proposed."""
        for name in ("docs/guide.md", "src/more.py"):
            with self.subTest(name):
                proposal = self.repair(paths=("src",))

                def show(captured: Any, proposal: Proposal = proposal, name: str = name) -> Any:
                    shown = proposal.show(captured)
                    copy = self.world.repairs.workspaces.leftovers()[0]
                    (copy / "files" / name).write_bytes(b"added later")
                    return shown

                self.assertIsNone(self.broken("path_escape" if name.startswith("docs") else "outside_plan", proposal, show)["proposal"])


class Failing(Proposals):
    def test_the_evidence_never_comes(self) -> None:
        proposal = self.repair()

        def lost(captured: Any) -> Any:
            raise OSError

        self.assertIsNotNone(self.broken("pipeline_failed", proposal, lost)["change"])

    def test_a_worker_that_does_not_start(self) -> None:
        def fail(settings: Any) -> None:
            raise RuntimeError("no such machine")

        self.world.backend.meddle = fail
        self.broken("pipeline_failed", self.repair())
        self.assertEqual({run["payload"]["state"] for run in self.world.store.records.history("worker.run")} - {"STARTING"}, {"FAILED"})
        self.world.backend.meddle = lambda settings: None
        for run in self.world.store.records.history("worker.run"):
            self.assertEqual(run["payload"]["outputs"], [])

    def test_damaged_evidence(self) -> None:
        def swapped(shown: Any) -> Any:
            return replace(shown, after=(shown.before[0], shown.after[1]))

        def cut(shown: Any) -> Any:
            return replace(shown, after=(shown.after[0][:-1], shown.after[1]))

        def another_run(shown: Any) -> Any:
            return replace(shown, after=(shown.after[0], shown.before[1]))

        for reason, damage in (("evidence_without_run", swapped), ("malformed_json", cut), ("evidence_without_run", another_run)):
            with self.subTest(damage.__name__):
                proposal = self.repair()
                self.broken(reason, proposal, lambda captured, p=proposal, d=damage: d(p.show(captured)))

    def test_permission_that_ends_while_testing(self) -> None:
        world = self.world

        def cancelled(proposal: Proposal) -> None:
            world.end(proposal.lease)

        def expired(proposal: Proposal) -> None:
            world.pass_time(20 * 60)

        def moved(proposal: Proposal) -> None:
            world.heads[REPOSITORY] = NEXT

        def revoked(proposal: Proposal) -> None:
            for run in world.store.records.history("worker.run"):
                world.store.revoke(run["payload"]["image"])

        for reason, change in (("lease_ended", cancelled), ("revoked", revoked), ("stale_base", moved), ("lease_expired", expired)):
            with self.subTest(reason):
                self.world.close()
                world = self.world = PipelineWorld(files=FILES)
                self.addCleanup(world.close)
                proposal = self.repair()

                def show(captured: Any, proposal: Proposal = proposal, change: Any = change) -> Any:
                    shown = proposal.show(captured)
                    change(proposal)
                    return shown

                result = proposal.run(show)
                self.assertEqual((result.record["payload"]["reason"], result.text, world.left_over()), (reason, None, []))
                self.nothing_open()

    def test_no_decision_for_this_change(self) -> None:
        for reason, changes in (("decision_denied", {"paths": ["docs/guide.md", "elsewhere"]}), ("resource_mismatch", {"subject": "sha256:" + "0" * 64})):
            with self.subTest(reason):
                proposal = self.repair()
                self.broken(reason, proposal, lambda captured, p=proposal, c=changes: replace(
                    p.show(captured), decision=p.permit(captured, **c)))

    def test_a_copy_that_cannot_be_deleted(self) -> None:
        """The paths stay owned, and the finished proposal is void."""
        world = self.world
        proposal = self.repair()
        with mock.patch.object(world.repairs.workspaces, "remove", side_effect=OSError):
            result = None
            with self.assertRaises(ContractError) as caught:
                result = proposal.run()
            self.assertEqual((caught.exception.code, result), ("cleanup_failed", None))
            self.refused("cleanup_failed", world.proposing.recover, {})
            self.refused("interrupted", proposal.run)
        self.assertNotEqual(states(world, KIND)[-1], "DESTROYED")
        self.assertEqual(len(world.proposing.recover({})), 1)
        self.nothing_open()
        self.free()
        self.assertEqual(world.store.records.history(KIND)[-1]["payload"]["text"], None)

    def test_recovery_needs_the_lease_back(self) -> None:
        proposal = self.repair()

        def killed(captured: Any) -> Any:
            raise Killed

        with self.assertRaises(Killed):
            proposal.run(killed)
        self.refused("lease_still_held", self.world.proposing.recover, {})
        self.assertEqual(len(self.world.proposing.recover({proposal.lease: proposal.release()})), 1)
        self.assertEqual(self.world.proposing.recover({}), [])
        self.free()


class Together(Proposals):
    def test_a_proposal_while_a_worker_runs(self) -> None:
        """Two agents at once on different paths. Neither can get at the other's."""
        world = self.world
        prepared = Prepared(world, edit=FIX).grant()
        other = Proposal(world, "documentation", DOCS, who="second", paths=("docs",), task="synthetic:task:2")
        results: list[Any] = []

        def meanwhile(path: Path, step: Any) -> None:
            for paths in (["src"], ["src/sum.py"], ["docs/guide.md"]):
                asked = world.acquire("second", write=True, paths=paths, base_sha=world.base, task="synthetic:task:3")
                results.append(asked.reason)
            results.append(other.run().succeeded)
            step()

        world.parse_in_worker(meanwhile)
        self.assertTrue(prepared.run().succeeded)
        self.assertEqual(results, ["writer_conflict"] * 3 + [True])
        self.assertEqual(world.left_over(), [])

    def test_one_fails_and_the_other_does_not_notice(self) -> None:
        world = self.world
        first = Proposal(world, "documentation", DOCS, paths=("docs",))
        second = Proposal(world, "repair", FIX, BAD, BAD, who="second", paths=("src",), task="synthetic:task:2")
        inner: list[Any] = []

        def show(captured: Any) -> Any:
            inner.append(second.run().record["payload"]["reason"])
            return first.show(captured)

        self.assertTrue(first.run(show).succeeded)
        self.assertEqual((inner, world.left_over()), (["failure_remains"], []))

    def test_parse_and_proposal_claim_the_lease_under_one_store_lock(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            world, other = (PipelineWorld(f"{name}/store", f"{name}/ledger", name, files=FILES) for _ in range(2))
            self.addCleanup(world.close)
            self.addCleanup(other.close)
            other.store.db.execute("PRAGMA busy_timeout = 25")
            prepared = Prepared(world, edit=FIX)
            world.end(prepared.lease)
            proposal = Proposal(world, "repair", FIX, BAD, GOOD)
            prepared.task = replace(prepared.task, lease=proposal.lease)
            # Pause the winning claimant after the exclusivity check but before its append.
            write = world.pipeline._write
            blocked = []

            def observe(*args: Any, **kwargs: Any) -> Any:
                with self.assertRaises(ContractError) as caught:
                    other.proposing._start(proposal.work, other.proposing._subject(proposal.work))
                blocked.append(caught.exception.code)
                return write(*args, **kwargs)

            with mock.patch.object(world.pipeline, "_write", observe):
                head, _ = world.pipeline.request(prepared.task)
            self.assertEqual(blocked, ["storage_unavailable"])
            self.assertEqual(head["payload"]["lease"], proposal.lease)
            self.refused("lease_in_use", other.proposing._start, proposal.work, other.proposing._subject(proposal.work))
            self.assertEqual(world.store.records.history(KIND), [])
            world.end(proposal.lease)

    def test_another_process_on_the_same_records(self) -> None:
        """It cannot start or recover while a worker runs. If it cleans up a live proposal, that one fails."""
        with tempfile.TemporaryDirectory() as name:
            world, other = (PipelineWorld(f"{name}/store", f"{name}/ledger", name, files=FILES) for _ in range(2))
            self.addCleanup(world.close)
            self.addCleanup(other.close)
            other.serial, other.documents = 1000, 1000
            prepared = Prepared(world, edit=FIX).grant()
            tried: list[str] = []

            def meanwhile(path: Path, step: Any) -> None:
                for call in (lambda: other.pipeline.recover({}), lambda: other.proposing.recover({})):
                    with self.assertRaises(ContractError) as caught:
                        call()
                    tried.append(caught.exception.code)
                step()

            world.parse_in_worker(meanwhile)
            self.assertTrue(prepared.run().succeeded)
            self.assertEqual(tried, ["runner_busy"] * 2)
            proposal = Proposal(world, "documentation", DOCS)

            def show(captured: Any) -> Any:
                shown = proposal.show(captured)
                self.refused("lease_still_held", other.proposing.recover, {})
                return shown

            result = proposal.run(show)
            self.assertEqual((result.succeeded, result.text, world.left_over()), (False, None, []))
            self.assertEqual(world.store.records.history("repair.proposal"), [])

    def test_an_executor_that_stops_answering(self) -> None:
        """Its process is gone, but nobody has seen that. Time alone must not hand over its paths."""
        world = self.world
        prepared = Prepared(world, edit=FIX).grant()

        def die(path: Path, step: Any) -> None:
            raise Killed

        world.parse_in_worker(die)
        with mock.patch.object(world.runner, "_destroy", side_effect=Killed), self.assertRaises(Killed):
            prepared.run()

        def next_writer() -> Any:
            return world.acquire("second", world.time, write=True, paths=["src"], base_sha=world.base, task="synthetic:task:2")

        self.assertEqual(next_writer().reason, "writer_conflict")
        world.pass_time(121)
        self.refused("executor_stalled", world.broker.require_live, prepared.lease, world.time)
        self.assertFalse(next_writer().allowed)
        world.backend.clean = False
        self.refused("teardown_failed", world.pipeline.recover, {prepared.lease: prepared.release()})
        self.assertFalse(next_writer().allowed)
        world.backend.clean = True
        self.assertEqual(len(world.pipeline.recover({prepared.lease: prepared.release()})), 1)
        self.assertTrue(next_writer().allowed)


class Interrupted(Proposals):
    def start(self, name: str, kept: Any = None) -> PipelineWorld:
        world = PipelineWorld(f"{name}/store", f"{name}/ledger", name, files=FILES)
        self.addCleanup(world.close)
        if kept:
            world.time, world.serial, world.documents = kept
        return world

    def dying(self, world: PipelineWorld, step: int, work: Callable[[], Any]) -> str | None:
        """Do ``work`` and die when it writes its ``step``-th record. Returns that record's kind."""
        append, seen, killed = world.store.records.append, 0, []

        def write(record: Any) -> Any:
            nonlocal seen
            seen += 1
            if killed or seen >= step:
                killed.append(record["envelope"]["kind"])
                raise Killed
            return append(record)

        def unless_dead(real: Callable[..., Any]) -> Callable[..., Any]:
            def call(*given: Any, **options: Any) -> Any:
                if killed:
                    raise Killed
                return real(*given, **options)
            return call

        with mock.patch.object(world.store.records, "append", write), \
                mock.patch.object(world.runner, "_destroy", unless_dead(world.runner._destroy)), \
                mock.patch.object(world.repairs, "close", unless_dead(world.repairs.close)), \
                mock.patch.object(world.broker, "settle", unless_dead(world.broker.settle)):
            try:
                work()
            except Killed:
                return str(killed[0])
        return None

    def killed_at(self, step: int, again: int | None = None) -> tuple[str | None, str | None]:
        """Kill the proposal at one step and, if ``again``, its recovery at another. Then recover."""
        with tempfile.TemporaryDirectory() as name:
            world = self.start(name)
            proposal = self.of(world)
            release, stages = proposal.release(), []
            stages.append(self.dying(world, step, lambda: self.assertTrue(world.proposing.run(proposal.work, proposal.show, release).succeeded)))
            for attempt in filter(None, (again,)):
                kept = world.time, world.serial, world.documents
                world.close()
                world = self.start(name, kept)
                stages.append(self.dying(world, attempt, lambda w=world: w.proposing.recover({proposal.lease: release})))
            kept = world.time, world.serial, world.documents
            world.close()
            world = self.world = self.start(name, kept)
            world.proposing.recover({proposal.lease: release})
            heads = world.store.records.history(KIND)
            if stages[0] is None:
                self.assertEqual(heads[-1]["payload"]["outcome"], "succeeded")
            elif heads:
                self.assertEqual((heads[-1]["payload"]["outcome"], heads[-1]["payload"]["reason"]), ("failed", "interrupted"))
                self.nothing_open()
            else:  # killed before anything was written, so nothing had happened
                world.broker.order(release, world.time)
            world.end_test_leases()
            self.assertEqual((world.left_over(), world.proposing.recover({})), ([], []))
            self.free()
            world.close()
        return stages[0], stages[1] if again else None

    def of(self, world: PipelineWorld) -> Proposal:
        return Proposal(world, "repair", FIX, BAD, GOOD)

    def test_killed_at_every_step(self) -> None:
        kinds: list[str | None] = []
        while not kinds or kinds[-1]:
            kinds.append(self.killed_at(len(kinds) + 1)[0])
        self.assertGreater(len(kinds), 20)
        self.assertGreaterEqual(set(kinds), {KIND, "repair.worktree", "repair.proposal", "worker.run", "task.settlement", "task.lease"})


class InterruptedRecovery(Interrupted):
    test_killed_at_every_step = None  # type: ignore[assignment]

    def of(self, world: PipelineWorld) -> Proposal:
        return Proposal(world, "documentation", DOCS)

    def test_recovery_killed_at_every_step(self) -> None:
        """Wherever the first process died, the second may die too, and the third still finishes."""
        combinations = 0
        for step in range(1, 40):
            second, ended = 1, False
            while not ended:
                first, stage = self.killed_at(step, second)
                ended = stage is None
                combinations += 1
                second += 1
            if first is None:
                break
        self.assertGreater(combinations, 20)


class Map(ContractTest):
    def test_the_acceptance_map_names_real_tests(self) -> None:
        folder = Path(__file__).parent
        text = (folder.parent / "src/task_pipeline/acceptance.md").read_text()
        code = "\n".join(path.read_text() for path in folder.glob("test_*.py"))
        names = set(re.findall(r"`(test_\w+)`", text))
        self.assertGreater(len(names), 60)
        self.assertEqual([name for name in names if f"def {name}(" not in code], [])
        for name in re.findall(r"`(test_\w+\.py)`", text):
            self.assertTrue((folder / name).exists(), name)


# Imported for its helpers, not to run it again.
del Tasks
