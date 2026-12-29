"""Rehearse the way from a model's tool call to work that somebody else has authorized.

The model proposes files and their content. That is data: it is checked, stored as digests and gives nobody
anything. Work starts only under a write lease that governance granted for exactly this suggestion.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from broker.scope import normal
from fzkml_common import ContractError, Record, reference, seal, verify
from gateway import Result, reply_digest
from patches.repairs import still_in

from .pipeline import edit_digest
from .proposing import PROPOSING, Captured, Proposed, Proposing, Shown, Work

SUGGESTION = "pipeline.suggestion"
TOOL = {"name": "propose_change", "arguments": [
    {"name": "content", "type": "string", "required": True, "maximum": 4096},
    {"name": "path", "type": "string", "required": True, "maximum": 512},
]}
"""The only tool this offers. A profile has to list it, and running it is not possible: it has no code."""


@dataclass(frozen=True)
class Suggestion:
    """What the model wants to change. ``edit`` stays in memory, and only its digest is stored."""

    record: Record
    edit: Mapping[str, bytes] = field(repr=False)

    @property
    def task(self) -> str:
        """The task a lease must name. Governance signs a capability for this name, so for this suggestion."""
        return task_of(self.record)


@dataclass(frozen=True)
class Carried:
    record: Record
    proposed: Proposed


def task_of(record: Record) -> str:
    return "suggestion:" + str(record["envelope"]["digest"]).removeprefix("sha256:")


class Suggesting:
    def __init__(self, proposing: Proposing) -> None:
        self.proposing, self.broker, self.records = proposing, proposing.broker, proposing.records

    def take(self, request: Record, result: Result) -> Suggestion:
        """Store what the model proposed. This starts nothing."""
        self.broker.store.refuse_nested()
        receipt, now = result.record, self.proposing.pipeline.runner.clock()
        verify(receipt)
        verify(request)
        said = receipt["payload"]
        subject = receipt["envelope"]["subject"]["id"]
        # The receipt has to be the gateway's own, and not one that only looks like it.
        if receipt["envelope"]["kind"] != "inference.receipt" or self.broker.ledger.head("inference.receipt", subject) != receipt:
            raise ContractError("unknown_receipt")
        if said["state"] != "COMPLETED" or said["request"] != request["envelope"]["digest"]:
            raise ContractError("no_usable_reply")
        if said["response_digest"] != reply_digest(result.text or "", result.tools):
            raise ContractError("reply_mismatch")
        edit = self._edit(result)
        lease = self.broker.require_live(said["lease"], now)
        if lease["mode"] != "read":
            # Whoever asks the model must not already hold the right to do what it says.
            raise ContractError("duties_not_separate")
        digest = receipt["envelope"]["digest"]
        if self.records.head(SUGGESTION, _subject(digest)) is not None:
            raise ContractError("already_suggested")
        record = self._write(None, "SUGGESTED", "nothing_authorized", now, subject=_subject(digest), inputs=[
            reference("receipt", receipt)], **{
            "receipt": digest, "build_digest": said["build_digest"], "asked_by": lease["agent"],
            "asked_under": said["lease"], "repository": lease["repository"], "base_sha": lease["base_sha"],
            "edit": edit_digest(edit), "files": len(edit),
        })
        return Suggestion(record, edit)

    def carry_out(
        self, suggestion: Suggestion, plan: Record, lease: str, issue: int,
        show: Callable[[Captured], Shown], release: Any,
    ) -> Carried:
        """Do the suggested change once in a disposable copy, under a lease granted for exactly this suggestion.

        ``show`` still has to bring the broker's decision for the finished diff and its test evidence.
        """
        self.broker.store.refuse_nested()
        now = self.proposing.pipeline.runner.clock()
        with self.records.transaction():
            head = self._claim(suggestion, plan, lease, now)
        return self._run_claimed(head, Work(plan, lease, suggestion.edit, issue), show, release, now)

    def _claim(self, suggestion: Suggestion, plan: Record, lease: str, now: str) -> Record:
        """Reserve single use in the same transaction that checks current authorization."""
        subject = suggestion.record["envelope"]["subject"]["id"]
        head = self.records.head(SUGGESTION, subject)
        if (head is None or head["payload"]["state"] != "SUGGESTED"
                or head["envelope"]["digest"] != suggestion.record["envelope"]["digest"]):
            raise ContractError("suggestion_used")
        about = head["payload"]
        if about["edit"] != edit_digest(suggestion.edit):
            raise ContractError("suggestion_mismatch")
        self._authorized(head, plan, lease, suggestion.edit, now)
        return self._write(head, "TAKEN", "lease_for_this_suggestion", now, plan=plan["envelope"]["digest"], lease=lease)

    def _run_claimed(self, head: Record, work: Work, show: Callable[[Captured], Shown], release: Any, now: str) -> Carried:
        try:
            proposed = self.proposing.run(work, show, release)
        except ContractError as error:
            if not self.records.find(PROPOSING, "lease", work.lease):  # refused before it began
                self._write(head, "ENDED", error.code, now, outcome="failed")
            raise
        ended = proposed.record["payload"]
        head = self._write(
            head, "ENDED", ended["reason"], self.proposing.pipeline.runner.clock(), outcome=ended["outcome"],
            work=proposed.record["envelope"]["digest"],
        )
        return Carried(head, proposed)

    def recover(self, releases: Mapping[str, Any] | None = None) -> list[str]:
        """Close what was taken up and never ended. Run ``Proposing.recover`` first, which clears up the work.

        Supply the holder's signed releases to also return leases whose claim was recorded before proposal
        work began. The approval is not replayed. A new task needs new authority.
        """
        self.broker.store.refuse_nested()
        closed = []
        for head in still_in(self.records, SUGGESTION, ("TAKEN",)):
            lease = head["payload"]["lease"]
            work = self.records.find(PROPOSING, "lease", lease)
            last = self.records.head(PROPOSING, work[0]["envelope"]["subject"]["id"]) if work else None
            if last is not None and last["payload"]["state"] != "DESTROYED":
                raise ContractError("interrupted")
            # The work may have ended well, just before this could be written down.
            done = last["payload"] if last else {"reason": "interrupted", "outcome": "failed"}
            if last is None and releases is not None:
                self.proposing.pipeline.end_lease(lease, releases.get(lease), self.proposing.pipeline.runner.clock())
            self._write(
                head, "ENDED", done["reason"], self.proposing.pipeline.runner.clock(), outcome=done["outcome"],
                work=last["envelope"]["digest"] if last else None,
            )
            closed.append(str(head["envelope"]["subject"]["id"]))
        return closed

    # Checks

    @staticmethod
    def _edit(result: Result) -> dict[str, bytes]:
        edit: dict[str, bytes] = {}
        if not result.tools:
            raise ContractError("nothing_suggested")
        for call in result.tools:
            if call.name != TOOL["name"]:
                raise ContractError("unknown_tool")
            path = call.arguments["path"]
            # The lease decides about paths later. This only refuses what is no path at all, or two for one file.
            if normal(path) != path or path in edit:
                raise ContractError("path_escape")
            try:
                edit[path] = call.arguments["content"].encode()
            except UnicodeEncodeError:
                raise ContractError("malformed_content") from None
        return edit

    def _authorized(self, head: Record, plan: Record, lease_id: str, edit: Mapping[str, bytes], now: str) -> None:
        about, lease = head["payload"], self.broker.require_live(lease_id, now)
        if lease["task"] != task_of(head) or lease_id == about["asked_under"]:
            raise ContractError("not_authorized")
        if (lease["repository"], lease["base_sha"]) != (about["repository"], about["base_sha"]):
            raise ContractError("stale_base")
        if plan["envelope"]["kind"] != "repair.plan":
            raise ContractError("wrong_record_kind")
        steps = plan["payload"]["steps"]
        if {step["path"] for step in steps} != set(edit) or any(step["change"] == "deleted" for step in steps):
            raise ContractError("plan_mismatch")

    def _write(
        self, previous: Record | None, state: str, reason: str, now: str, *, subject: str | None = None,
        inputs: Any = (), **changes: Any,
    ) -> Record:
        base = previous["payload"] if previous else {
            "schema_version": "1.0.0", "plan": None, "lease": None, "work": None, "outcome": None,
        }
        record = seal(
            kind=SUGGESTION, subject_id=subject or str(previous and previous["envelope"]["subject"]["id"]),
            payload={**base, **changes, "state": state, "reason": reason}, purpose="evidence",
            actor={"id": "execution:pipeline", "role": "producer"}, policy_epoch=self.records.epoch, created_at=now,
            outcome="NO_DECISION", reasons=[reason], inputs=list(inputs),
            invalidated_by=["base_changed", "decision_revoked", "model_revoked"], previous=previous,
        )
        if not self.records.append(record):
            raise ContractError("suggestion_used")
        return record


def _subject(receipt: str) -> str:
    return "pipeline:suggestion:" + receipt.removeprefix("sha256:")
