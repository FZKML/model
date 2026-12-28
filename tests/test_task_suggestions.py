"""From a model's tool call to supervised work, and every way around the authorization in between (#145).

The model is a mock with written replies, workers are mocks, and all repositories are synthetic and disposable.
"""

import json
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from broker_support import LIMITS, REPOSITORY
from fzkml_common import ContractError
from gateway import Message, Reply, Result, ToolCall
from gateway_support import PUBLIC, SECRET, GatewayWorld
from patch_support import FIXED, run_git
from pipeline_support import PipelineWorld, Proposal
from support import copy, reseal
from task_pipeline import Carried, Suggesting, Suggestion
from task_pipeline.suggesting import SUGGESTION, TOOL, task_of

from test_patch_lifecycle import BAD, FILES, GOOD
from test_task_pipeline import Tasks
import test_task_proposals  # Its classes stay there, so that their tests run once.
from test_task_proposals import snapshot


def call(path: str, content: str, number: int = 1, name: str = "propose_change") -> ToolCall:
    return ToolCall(f"call-{number}", name, json.dumps({"path": path, "content": content}))


REPAIR = call("src/sum.py", FIXED.decode())


class SuggestingWorld(PipelineWorld, GatewayWorld):
    """Asking and doing under one governance, with different leases."""

    def __init__(self, store: str = ":memory:", ledger: str = ":memory:", directory: str | None = None,
                 asking: bool = True, **repository: Any) -> None:
        super().__init__(store, ledger, directory, **repository)
        self.suggesting = Suggesting(self.proposing)
        self.asking = self.asker() if asking else ""

    def asker(self, **changes: Any) -> str:
        return self.lease("writer", self.time, **{
            "operations": ["request_inference"], "base_sha": self.base, "task": "synthetic:asking",
            "budget": {**LIMITS, "actions": 50, "output_bytes": 4 << 20, "cost_microunits": 1000000}, **changes})

    def renew(self, actions: int = 50) -> None:
        """No lease but the ones below."""

    def permit(self, *given: Any, **options: Any) -> Any:
        return GatewayWorld.permit(self, *given, **options)

    def ask(self, *calls: Any, **changes: Any) -> tuple[Any, Result]:
        """What the mock answers. The request is kept, because the suggestion is bound to it."""
        self.name, self.now = self.asking, self.time
        messages = (Message("user", f"{SECRET} repair it", PUBLIC),)
        profile = self.profile(tools=[TOOL])
        request = self.ask_model(profile, messages, tools=["propose_change"], **changes)
        script = calls if len(calls) == 1 and not isinstance(calls[0], ToolCall) else (
            Reply(self.identity, "tool_calls", "", tuple(calls), 3, 1),)
        result = self.gateway(*script).infer(
            request, messages, profile=profile, decision=self.permit(request), model=self.proof)
        return request, result

    def suggest(self, *calls: ToolCall) -> Suggestion:
        return self.suggesting.take(*self.ask(*(calls or (REPAIR,))))

    def work(self, suggestion: Suggestion, kind: str = "repair", before: Any = BAD, after: Any = GOOD, **options: Any) -> Proposal:
        """What others add: a plan, a write lease that governance grants for this task, and later the evidence."""
        return Proposal(self, kind, dict(suggestion.edit), before, after, **{"task": suggestion.task, **options})

    def carry(self, suggestion: Suggestion, work: Proposal, **changes: Any) -> Carried:
        given = {"plan": work.plan, "lease": work.lease, "issue": 145, "show": work.show, **changes}
        return self.suggesting.carry_out(suggestion, **{"release": given.pop("release", None) or work.release(), **given})


class Suggestions(Tasks):
    def setUp(self) -> None:
        super().setUp()
        self.world.close()
        self.world: Any = SuggestingWorld(files=FILES)
        self.addCleanup(self.world.close)
        self.before = snapshot(self.world.source)

    def tearDown(self) -> None:
        self.assertEqual(snapshot(self.world.source), self.before)

    def states(self) -> list[tuple[str, str]]:
        return [(item["payload"]["state"], item["payload"]["reason"]) for item in self.world.store.records.history(SUGGESTION)]

    def rejects(self, code: str, work: Callable[[], Any]) -> None:
        with self.assertRaises(ContractError) as caught:
            work()
        self.assertEqual(caught.exception.code, code)

    def nothing_happened(self) -> None:
        self.assertEqual(self.states()[1:], [])
        self.assertEqual(self.world.store.records.history("repair.worktree"), [])


class TheWholeWay(Suggestions):
    def test_a_repair(self) -> None:
        world = self.world
        suggestion = world.suggest()
        first = suggestion.record["payload"]
        self.assertEqual((first["state"], first["reason"], first["plan"], first["lease"]),
                         ("SUGGESTED", "nothing_authorized", None, None))
        self.assertEqual(first["asked_under"], world.asking)
        # Until somebody else acts there is no write lease, and no copy that the edit could be in.
        self.assertFalse(any(item["payload"]["mode"] == "write" for item in world.store.records.history("task.lease")))
        self.nothing_happened()
        done = world.carry(suggestion, world.work(suggestion))
        self.assertTrue(done.proposed.succeeded)
        self.assertEqual(self.states()[1:], [("TAKEN", "lease_for_this_suggestion"), ("ENDED", "all_checks_passed")])
        self.assertEqual(done.record["payload"]["work"], done.proposed.record["envelope"]["digest"])
        # Success still decides nothing. The proposal waits for its reviewer.
        self.assertEqual(done.record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertIn(b"+    return a + b", done.proposed.diff)
        stored = b"".join(bytes(row[0]) for row in world.store.records.db.execute("SELECT body FROM records WHERE kind = ?", (SUGGESTION,)))
        for private in (b"src/sum.py", b"return a", SECRET.encode()):
            self.assertNotIn(private, stored)
        world.end(world.asking, now=world.time)
        self.assertEqual(world.left_over(), [])

    def test_several_files(self) -> None:
        world = self.world
        suggestion = world.suggest(call("docs/guide.md", "# Better\n"), call("docs/new.md", "# New\n", 2))
        done = world.carry(suggestion, world.work(suggestion, "documentation", None, None))
        self.assertEqual((done.proposed.succeeded, done.record["payload"]["files"]), (True, 2))


class NotAuthorized(Suggestions):
    def refused(self, code: str, suggestion: Suggestion, work: Proposal, **changes: Any) -> None:
        with self.subTest(code):
            self.rejects(code, lambda: self.world.carry(suggestion, work, **changes))
            self.nothing_happened()

    def test_a_lease_for_something_else(self) -> None:
        world = self.world
        suggestion = world.suggest()
        work = world.work(suggestion, task="synthetic:task:7")
        self.refused("not_authorized", suggestion, work)
        self.refused("not_authorized", suggestion, work, lease=world.asking)
        world.broker.order(work.release(), world.time)
        self.refused("lease_ended", suggestion, work)
        # The model cannot name a task, so it cannot choose which permission it gets.
        self.assertNotIn("task", {item["name"] for item in TOOL["arguments"]})

    def test_the_plan_or_the_content_was_swapped(self) -> None:
        world = self.world
        suggestion = world.suggest()
        work = world.work(suggestion)
        self.refused("suggestion_mismatch", Suggestion(suggestion.record, {"src/sum.py": b"import os\n"}), work)
        self.refused("suggestion_mismatch", Suggestion(suggestion.record, {**suggestion.edit, "src/b.py": b""}), work)
        world.broker.order(work.release(), world.time)
        other = Proposal(world, "repair", dict(suggestion.edit), BAD, GOOD, planned={"src/other.py": b""}, task=suggestion.task)
        self.refused("plan_mismatch", suggestion, other)

    def test_a_record_that_is_not_the_stored_one(self) -> None:
        world = self.world
        suggestion = world.suggest()
        work = world.work(suggestion)
        forged = copy(suggestion.record)
        forged["payload"]["edit"] = "sha256:" + "0" * 64
        self.refused("suggestion_used", Suggestion(reseal(forged), suggestion.edit), work)

    def test_only_once(self) -> None:
        world = self.world
        asked = world.ask(REPAIR)
        suggestion = world.suggesting.take(*asked)
        self.rejects("already_suggested", lambda: world.suggesting.take(*asked))
        work = world.work(suggestion)
        self.assertTrue(world.carry(suggestion, work).proposed.succeeded)
        self.rejects("suggestion_used", lambda: world.carry(suggestion, work))
        self.assertEqual(len(world.store.records.history("repair.proposal")), 1)

    def test_a_base_that_has_moved(self) -> None:
        world = self.world
        suggestion = world.suggest()
        world.base = world.heads[REPOSITORY] = run_git(
            world.source, "-c", "user.name=s", "-c", "user.email=s@example.invalid", "commit-tree", "-p", world.base,
            "-m", "next", f"{world.base}^{{tree}}")
        self.before = snapshot(world.source)
        self.refused("stale_base", suggestion, world.work(suggestion))


class WhatTheModelSays(Suggestions):
    def test_no_usable_suggestion(self) -> None:
        world = self.world
        for code, *calls in (
            ("nothing_suggested", "Please change src/sum.py"),
            ("path_escape", call("../outside.py", "x")), ("path_escape", call("/etc/passwd", "x")),
            ("path_escape", call("src//sum.py", "x")),
            ("path_escape", call("a.py", "x"), call("a.py", "y", 2)),
            ("no_usable_reply", call("src/sum.py", "x", name="run_shell")),
            ("no_usable_reply", ToolCall("call-1", "propose_change", '{"path": "a", "content": "b", "approved": true}')),
            ("no_usable_reply", RuntimeError("x")),
        ):
            with self.subTest(code):
                asked = world.ask(*calls)
                self.rejects(code, lambda asked=asked: world.suggesting.take(*asked))
        self.assertEqual(self.states(), [])

    def test_a_reply_that_the_gateway_did_not_record(self) -> None:
        world = self.world
        request, result = world.ask(REPAIR)
        other, _ = world.ask(REPAIR)
        swapped = replace(result.tools[0], arguments={"path": "src/sum.py", "content": "import os\n"})
        forged = copy(result.record)
        forged["payload"]["lease"] = "lease:" + "0" * 64
        for code, given, changed in (
            ("reply_mismatch", request, replace(result, tools=(swapped,))),
            ("reply_mismatch", request, replace(result, tools=())),
            ("no_usable_reply", other, result),
            ("unknown_receipt", request, replace(result, record=reseal(forged))),
            ("unknown_receipt", request, replace(result, record=request)),
        ):
            with self.subTest(code):
                self.rejects(code, lambda given=given, changed=changed: world.suggesting.take(given, changed))
        self.assertEqual(self.states(), [])

    def test_whoever_may_write_may_not_ask(self) -> None:
        world = self.world
        world.end(world.asking, now=world.time)
        world.asking = world.asker(write=True, paths=["src"], operations=["request_inference", "propose_patch"], task="synthetic:both")
        asked = world.ask(REPAIR)
        self.rejects("duties_not_separate", lambda: world.suggesting.take(*asked))

    def test_a_path_outside_the_lease(self) -> None:
        world = self.world
        suggestion = world.suggest(call("docs/guide.md", "# Better\n"))
        done = world.carry(suggestion, world.work(suggestion, "documentation", None, None, paths=("src",)))
        self.assertEqual((done.record["payload"]["outcome"], done.record["payload"]["reason"]), ("failed", "path_escape"))
        self.assertEqual((done.proposed.proposal, done.proposed.diff, done.proposed.text), (None, None, None))

    def test_the_lease_alone_is_not_enough(self) -> None:
        """The finished diff needs its own decision and evidence, whatever the model said about it."""
        world = self.world
        suggestion = world.suggest()
        work = world.work(suggestion)

        def show(captured: Any) -> Any:
            shown = work.show(captured)
            return replace(shown, decision=work.permit(captured, subject="sha256:" + "0" * 64))

        done = world.carry(suggestion, work, show=show)
        self.assertEqual((done.record["payload"]["outcome"], done.proposed.diff), ("failed", None))
        again = world.suggest()
        failing = world.carry(again, world.work(again, "repair", BAD, BAD))
        self.assertEqual((failing.record["payload"]["outcome"], failing.proposed.diff), ("failed", None))


class SuggestionInterrupted(test_task_proposals.Interrupted):
    """The process ends at every write between taking up a suggestion and the end of its work."""

    test_killed_at_every_step = None  # type: ignore[assignment]

    def start(self, name: str, kept: Any = None) -> Any:
        world = SuggestingWorld(f"{name}/store", f"{name}/ledger", name, asking=not kept, files=FILES)
        self.addCleanup(world.close)
        if kept:
            world.time, world.serial, world.documents = kept
        return world

    def once(self, step: int) -> str | None:
        with tempfile.TemporaryDirectory() as name:
            world = self.start(name)
            suggestion = world.suggest()
            work = world.work(suggestion)
            release = work.release()
            died = self.dying(world, step, lambda: world.carry(suggestion, work, release=release))
            kept = world.time, world.serial, world.documents
            world.close()
            world = self.start(name, kept)
            if world.store.records.head(SUGGESTION, suggestion.record["envelope"]["subject"]["id"])["payload"]["state"] == "TAKEN" \
                    and world.store.records.history("pipeline.proposal"):
                last = world.store.records.history("pipeline.proposal")[-1]["payload"]["state"]
                if last != "DESTROYED":
                    with self.assertRaises(ContractError):  # The work is cleared up first.
                        world.suggesting.recover()
            world.proposing.recover({work.lease: release})
            world.suggesting.recover()
            self.assertEqual(world.suggesting.recover(), [])
            head = world.store.records.head(SUGGESTION, suggestion.record["envelope"]["subject"]["id"])["payload"]
            proposals = world.store.records.history("pipeline.proposal")
            if head["state"] == "SUGGESTED":
                self.assertEqual((step, proposals), (1, []))
            else:
                self.assertEqual(head["state"], "ENDED")
                expected = proposals[-1]["payload"]["outcome"] if proposals else "failed"
                self.assertEqual(head["outcome"], expected)
                with self.assertRaises(ContractError) as caught:
                    world.carry(suggestion, work, release=release)
                self.assertEqual(caught.exception.code, "suggestion_used")
            self.assertLessEqual(len(world.store.records.history("repair.worktree")), 2)
            world.close()
        return died

    def test_killed_at_every_step_of_the_work(self) -> None:
        kinds: list[str | None] = []
        while not kinds or kinds[-1]:
            kinds.append(self.once(len(kinds) + 1))
        self.assertGreater(len(kinds), 20)
        self.assertLessEqual({SUGGESTION, "pipeline.proposal", "repair.worktree", "task.lease"}, set(kinds))
        self.assertEqual(task_of({"envelope": {"digest": "sha256:ab"}}), "suggestion:ab")



if __name__ == "__main__":
    unittest.main()
