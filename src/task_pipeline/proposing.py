"""Rehearse one planned change: from the plan over a disposable copy and its tests to pull request text.

The plan, the edit and the evidence come from the caller. Whether they hold is decided by the patch checks.
This connects them, writes down every step, and gives out nothing unless all of it went well.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, seal, sha256
from patches import Change, pull_request
from patches.repairs import still_in
from patches.tests_changed import touched

from .pipeline import TASK, Pipeline, apply_edit, edit_digest

PROPOSING = "pipeline.proposal"
_OPEN = ("STARTED", "CAPTURED", "SUBMITTED")


@dataclass(frozen=True)
class Work:
    """What is to be proposed. ``edit`` maps paths to new content, or to None to delete the file."""

    plan: Record
    lease: str
    edit: Mapping[str, bytes | None]
    issue: int


@dataclass(frozen=True)
class Captured:
    """What the edit came to, and the trees that have to be tested. ``before`` is None if no test is needed."""

    change: Change
    before: str | None
    after: str
    original: str | None
    """The new code with the old tests, only if the change touches existing tests."""


@dataclass(frozen=True)
class Shown:
    """The broker's decision for exactly this change, and what the tests said."""

    decision: Record
    before: tuple[bytes, Record] | None
    after: tuple[bytes, Record] | None
    targets: Sequence[str]
    test_map: Mapping[str, Sequence[str]]
    limitations: Sequence[str]
    original: tuple[bytes, Record] | None = None
    residual_risks: Sequence[str] = ()
    policy_review: Any = None


@dataclass(frozen=True)
class Proposed:
    record: Record
    proposal: Record | None = None
    diff: bytes | None = None
    text: Mapping[str, str] | None = None
    """All three only when every step succeeded. Nothing was pushed or opened."""

    @property
    def succeeded(self) -> bool:
        return self.record["payload"]["outcome"] == "succeeded"


class Proposing:
    def __init__(self, pipeline: Pipeline) -> None:
        self.pipeline = pipeline
        self.repairs, self.broker, self.records = pipeline.repairs, pipeline.broker, pipeline.records

    def run(self, work: Work, show: Callable[[Captured], Shown], release: Any) -> Proposed:
        """Do the planned change once. Any failure is recorded, and the lease ends either way.

        ``show`` gets the captured change and returns the evidence for it. ``release`` is the holder's order that
        gives the lease back. Calling again after the end returns the same record without doing anything.
        """
        self.broker.store.refuse_nested()
        self.pipeline.only_mock()
        subject = self._subject(work)
        head = self.records.head(PROPOSING, subject)
        if head is not None:
            if head["payload"]["state"] == "DESTROYED":
                return Proposed(head)
            raise ContractError("interrupted")
        self.pipeline.releases(release, work.lease)
        head = self._start(work, subject)
        done = None
        try:
            head, done = self._propose(head, work, show)
            reason = "all_checks_passed"
        except ContractError as error:
            reason = error.code
        except Exception:  # whatever broke, nothing was shown
            reason = "pipeline_failed"
        # The steps that were written before a failure still count.
        head = self.records.head(PROPOSING, subject) or head
        ended = self._finish(head, reason, done is not None, release)
        return Proposed(ended, *done) if done else Proposed(ended)

    def recover(self, releases: Mapping[str, Any]) -> list[str]:
        """After an interruption: destroy what is left, void what was proposed and close it as failed.

        Use like ``Pipeline.recover``, which has to run as well. Each may run first.
        """
        self.broker.store.refuse_nested()
        self.pipeline.clean_up()
        closed = []
        for head in still_in(self.records, PROPOSING, _OPEN):
            self._finish(head, "interrupted", False, releases.get(head["payload"]["lease"]))
            closed.append(str(head["envelope"]["subject"]["id"]))
        return closed

    # Parts of a run

    def _start(self, work: Work, subject: str) -> Record:
        now = self.pipeline.runner.clock()
        self.records.require_current(work.plan)
        plan = work.plan["payload"]
        lease = self.broker.require_live(work.lease, now)
        if work.plan["envelope"]["kind"] != "repair.plan":
            raise ContractError("wrong_record_kind")
        if lease["mode"] != "write" or "propose_patch" not in lease["operations"]:
            raise ContractError("operation_not_allowed")
        if any(plan[name] != lease[name] for name in ("task", "repository", "base_sha")):
            raise ContractError("plan_mismatch")
        if self.records.find(PROPOSING, "lease", work.lease) or self.records.find(TASK, "lease", work.lease):
            raise ContractError("lease_in_use")
        return self._write(None, "STARTED", "started", now, subject=subject, **{
            "plan": work.plan["envelope"]["digest"], "kind": plan["kind"], "edit": edit_digest(work.edit),
            "lease": work.lease, "repository": lease["repository"], "base_sha": lease["base_sha"],
            "expires_at": lease["expires_at"],
        })

    def _propose(
        self, head: Record, work: Work, show: Callable[[Captured], Shown]
    ) -> tuple[Record, tuple[Record, bytes, dict[str, str]]]:
        clock = self.pipeline.runner.clock
        worktree = self.repairs.open(work.lease, clock())
        try:
            apply_edit(worktree, work.edit)
            captured = self._captured(self.repairs.capture(worktree), worktree, str(work.plan["payload"]["kind"]))
            head = self._write(head, "CAPTURED", "edit_captured", clock(), change=change_payload(captured.change))
            shown = show(captured)
            proposal, diff = self.repairs.submit(
                worktree, shown.decision, before=shown.before, after=shown.after, original=shown.original,
                targets=shown.targets, test_map=shown.test_map, limitations=shown.limitations,
                residual_risks=shown.residual_risks, policy_review=shown.policy_review, plan=work.plan, now=clock(),
            )
            about = proposal["payload"]
            head = self._write(
                head, "SUBMITTED", about["reason"], clock(), proposal=proposal["envelope"]["digest"],
            )
            if about["status"] != "PROPOSED":
                raise ContractError(about["reason"])
            # The copy could have changed while the tests ran.
            if about["diff"]["digest"] != captured.change.digest or sha256(diff) != captured.change.digest:
                raise ContractError("evidence_mismatch")
            text = pull_request(proposal, work.issue)
            head = self._write(head, "SUBMITTED", "text_prepared", clock(), text=sha256(canonical(text)))
            return head, (proposal, diff, text)
        finally:
            self.repairs.close(worktree, clock())

    def _captured(self, change: Change, worktree: Any, kind: str) -> Captured:
        before: str | None = change.base_tree
        if kind == "documentation":
            before = None
        elif kind == "feature":
            before = self.repairs.new_tests_tree(worktree)
        return Captured(
            change, before, change.new_tree, self.repairs.old_tests_tree(worktree) if touched(change) else None)

    def _finish(self, head: Record, reason: str, succeeded: bool, release: Any) -> Record:
        lease, now = head["payload"]["lease"], self.pipeline.runner.clock()
        self.pipeline.end_lease(lease, release, now)
        if not succeeded:
            # Also a proposal that was written just before the interruption, which this record does not know yet.
            self.repairs.withdraw(lease, now)
        self.pipeline.copy_gone(lease)
        return self._write(
            head, "DESTROYED", reason, now, outcome="succeeded" if succeeded else "failed",
            **({} if succeeded else {"text": None}),
        )

    # Helpers

    @staticmethod
    def _subject(work: Work) -> str:
        parts = {
            "plan": work.plan["envelope"]["digest"], "lease": work.lease, "edit": edit_digest(work.edit),
            "issue": work.issue,
        }
        return "pipeline:proposal:" + sha256(canonical(parts)).removeprefix("sha256:")

    def _write(
        self, previous: Record | None, state: str, reason: str, now: str, *, subject: str | None = None, **changes: Any
    ) -> Record:
        base = previous["payload"] if previous else {
            "schema_version": "1.0.0", "change": None, "proposal": None, "text": None, "outcome": None,
        }
        record = seal(
            kind=PROPOSING, subject_id=subject or str(previous and previous["envelope"]["subject"]["id"]),
            payload={**base, **changes, "state": state, "reason": reason}, purpose="evidence",
            actor={"id": "execution:pipeline", "role": "producer"}, policy_epoch=self.records.epoch, created_at=now,
            # Success means that a reviewer may look at it. Whether it is right is for them.
            outcome={"succeeded": "NO_DECISION", "failed": "FAIL"}.get(str(changes.get("outcome")), "NOT_APPLICABLE"),
            reasons=[reason], invalidated_by=["base_changed", "decision_revoked", "plan_changed"], previous=previous,
        )
        self.records.append(record)
        return record


def change_payload(change: Change) -> dict[str, Any]:
    return {
        "digest": change.digest, "base_tree": change.base_tree, "new_tree": change.new_tree, "files": len(change.files),
    }
