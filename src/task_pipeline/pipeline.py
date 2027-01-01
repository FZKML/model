"""Rehearse one task: parse a synthetic source in a mock worker, then try an edit in a disposable copy.

Broker, worker, parser and patch checks each decide for themselves. This only connects them, writes
down every step, and makes sure that nothing is left over however the task ends.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from broker.scope import covers, normal
from fzkml_common import ContractError, Record, canonical, seal, sha256, verify
from parsing import Parsing, Placement, worker_job
from patches import Repairs, Worktree, is_protected
from patches.repairs import still_in
from worker import Runner, plan
from worker.config import settings_digest

TASK = "pipeline.task"
_OPEN = ("STARTED", "COLLECTED")
_NEEDS = {"run_worker", "propose_patch"}


@dataclass(frozen=True)
class Task:
    """What is asked for. ``edit`` maps paths to new content, or to None to delete the file."""

    request: Record
    image: Any
    lease: str
    edit: Mapping[str, bytes | None]


@dataclass(frozen=True)
class Result:
    record: Record
    document: Record | None = None
    """The parsed document, only when every step succeeded. Nothing else may be indexed."""

    @property
    def succeeded(self) -> bool:
        return self.record["payload"]["outcome"] == "succeeded"


class Pipeline:
    def __init__(self, parsing: Parsing, runner: Runner, repairs: Repairs) -> None:
        if runner.broker is not repairs.broker or parsing.records is not runner.records:
            raise ContractError("different_stores")
        self.parsing, self.runner, self.repairs = parsing, runner, repairs
        self.broker = runner.broker
        self.records = runner.records

    # Steps

    def request(self, task: Task) -> tuple[Record, Record]:
        """Record what is wanted, and return it with the worker job the broker has to allow.

        Refuses real sources and real backends here, before anyone has opened the source.
        """
        self.broker.store.refuse_nested()
        task = replace(task, edit=dict(task.edit))
        now = self.runner.clock()
        self._only_synthetic(task)
        image = self.runner.check_image(task.image, now)
        job = worker_job(task.request, image["digest"])
        subject = self._subject(task)
        with self.records.transaction():
            known = self.records.head(TASK, subject)
            if known:
                return known, job
            lease = self.claim_lease(task.lease, now, _NEEDS)
            source = task.request["payload"]["source"]
            # The plan asks for a real boundary. What the worker will report is the one this runner has.
            settings = {**plan(job, image), "boundary": self.runner.backend.boundary}
            record = self._write(None, "REQUESTED", "requested", now, subject=subject, **{
                "request": task.request["envelope"]["digest"], "edit": edit_digest(task.edit),
                "source": {"identity": source["identity"], "digest": source["digest"]},
                "job": job["envelope"]["digest"], "image": image["digest"], "settings": settings_digest(settings),
                "lease": task.lease, "repository": lease["repository"], "base_sha": lease["base_sha"],
                "expires_at": lease["expires_at"],
            })
        return record, job

    def grant(self, task: Task, decision: Record) -> Record:
        """Bind the broker's decision to the task. The worker spends it, not we."""
        head = self._head(task)
        state = head["payload"]["state"]
        digest = decision["envelope"]["digest"]
        if state != "REQUESTED":
            if head["payload"]["decision"] == digest:
                return head
            raise ContractError("already_granted")
        # Only the broker's own record of the decision counts.
        stored = self.broker.ledger.get(digest)
        if stored is None or stored != decision or stored["envelope"]["kind"] != "task.decision":
            raise ContractError("unknown_decision")
        about = stored["payload"]
        if not about["allowed"]:
            raise ContractError("decision_denied")
        if (about["operation"], about["subject"]) != ("run_worker", head["payload"]["job"]):
            raise ContractError("resource_mismatch")
        if about["lease"] != task.lease:
            raise ContractError("holder_mismatch")
        return self._write(head, "GRANTED", "granted", self.runner.clock(), decision=digest)

    def run(
        self, task: Task, read: Callable[[], bytes], *, decision: Record, crossing: tuple[Any, Any], rights: Record,
        release: Any,
    ) -> Result:
        """Do the granted task once. Any failure is recorded, and the lease ends either way.

        ``release`` is the holder's order that gives the lease back. Calling again after the end returns
        the same record without doing anything. After an interruption, call ``recover`` first.
        """
        self.broker.store.refuse_nested()
        task = replace(task, edit=dict(task.edit))
        self._only_synthetic(task)
        head = self._head(task)
        state = head["payload"]["state"]
        if state == "DESTROYED":
            return Result(head)
        if state != "GRANTED":
            raise ContractError("interrupted" if state in _OPEN else "not_granted")
        if decision["envelope"]["digest"] != head["payload"]["decision"]:
            raise ContractError("resource_mismatch")
        now = self.runner.clock()
        self.broker.check_release(release, task.lease, now)
        head = self._write(head, "STARTED", "started", now)
        document = None
        try:
            lease = self.broker.require_live(task.lease, now)
            if self.broker.heads(lease["repository"]) != lease["base_sha"]:
                raise ContractError("stale_base")
            paths = _edit_paths(task.edit, lease["paths"])
            protected = self.repairs.protected.get(lease["repository"], ())
            if any(is_protected(path, protected) for path in paths):
                raise ContractError("protected_path")
            outcome = self.parsing.parse(
                task.request, read(), crossing=crossing, rights=rights, now=self.runner.clock(),
                worker=Placement(self.runner, task.image, decision),
            )
            head = self._collected(head, outcome.run, outcome.document)
            if outcome.document is None:
                raise ContractError(outcome.run["payload"]["reason"])
            head = self._preflight(head, task)
            document, reason = outcome.document, "all_checks_passed"
        except ContractError as error:
            reason = error.code
        except Exception:  # whatever broke, the task did not succeed
            reason = "pipeline_failed"
        ended = self._finish(head, reason, document is not None, release)
        return Result(ended, document)

    def recover(self, releases: Mapping[str, Any]) -> list[str]:
        """After an interruption: destroy what is left and close every open task as failed.

        ``releases`` holds the holder's order for each lease that is still live. Raises if a lease cannot
        be ended or something cannot be removed, and can then be called again. Never resumes work: ask
        for a new lease and start again.
        """
        self.broker.store.refuse_nested()
        self.clean_up()
        closed = []
        for head in still_in(self.records, TASK, _OPEN):
            self._finish(head, "interrupted", False, releases.get(head["payload"]["lease"]))
            closed.append(str(head["envelope"]["subject"]["id"]))
        return closed

    # Parts of a run

    def _collected(self, head: Record, run: Record, document: Record | None) -> Record:
        placed = run["payload"]["worker"]
        worker = self.records.get(placed["run"])
        if placed["boundary"] not in (None, "mock") or worker is None or (
            worker["payload"]["decision"] != head["payload"]["decision"]
            or worker["payload"]["job"] != head["payload"]["job"]
            or worker["payload"]["settings"] not in (None, head["payload"]["settings"])
        ):
            raise ContractError("evidence_mismatch")
        output = run["payload"]["output"]
        if document is not None:
            verify(document)
            if output["digest"] != document["envelope"]["subject"]["digest"]:
                raise ContractError("evidence_mismatch")
        return self._write(
            head, "COLLECTED", run["payload"]["reason"], self.runner.clock(), worker_run=placed["run"],
            parser_run=run["envelope"]["digest"], document=output["digest"] if output else None,
        )

    def _preflight(self, head: Record, task: Task) -> Record:
        """Make the edit in a disposable copy and let the patch checks look at it."""
        now = self.runner.clock()
        worktree = self.repairs.open(task.lease, now)
        try:
            apply_edit(worktree, task.edit)
            change = self.repairs.capture(worktree)
            return self._write(head, "COLLECTED", "edit_captured", self.runner.clock(), change={
                "digest": change.digest, "base_tree": change.base_tree, "new_tree": change.new_tree,
                "files": len(change.files),
            })
        finally:
            self.repairs.close(worktree, self.runner.clock())

    def _finish(self, head: Record, reason: str, succeeded: bool, release: Any) -> Record:
        """End the lease and prove that nothing is left. Otherwise the task stays open."""
        now = self.runner.clock()
        lease = head["payload"]["lease"]
        self.end_lease(lease, release, now)
        decision = head["payload"]["decision"]
        worker = self.records.head("worker.run", "worker:run:" + decision.removeprefix("sha256:"))
        if worker is not None and worker["payload"]["teardown"] != "CLEAN":
            raise ContractError("teardown_failed")
        self.copy_gone(lease)
        known = {} if worker is None else {"worker_run": worker["envelope"]["digest"]}
        return self._write(
            head, "DESTROYED", reason, now, outcome="succeeded" if succeeded else "failed", **known,
        )

    # Shared with ``Proposing``

    def only_mock(self) -> None:
        if self.runner.backend.boundary != "mock":
            raise ContractError("execution_disabled")

    def claim_lease(self, lease_id: str, now: str, operations: set[str]) -> dict[str, Any]:
        """Check eligibility and exclusivity inside the transaction that records the task's claim."""
        if not self.records.db.in_transaction:
            raise ContractError("writer_transaction_required")
        lease = self.broker.require_live(lease_id, now)
        if lease["mode"] != "write" or not set(lease["operations"]) >= operations:
            raise ContractError("operation_not_allowed")
        if any(self.records.find(kind, "lease", lease_id) for kind in (TASK, "pipeline.proposal")):
            raise ContractError("lease_in_use")
        return lease

    def clean_up(self) -> None:
        """Destroy workers and copies that an interruption left behind."""
        self.runner.recover()
        self.repairs.recover(self.runner.clock())

    def end_lease(self, lease: str, release: Any, now: str) -> None:
        """Give the lease back, or raise if it is still live afterwards."""
        if release is not None:
            self.releases(release, lease)
            self.broker.order(release, now)
        try:
            self.broker.require_live(lease, now)
        except ContractError:
            pass
        else:
            raise ContractError("lease_still_held")

    def copy_gone(self, lease: str) -> None:
        copy = self.records.head("repair.worktree", "repair:worktree:" + lease.rsplit(":", 1)[1])
        if copy is not None and copy["payload"]["state"] != "REMOVED":
            raise ContractError("cleanup_failed")

    # Helpers

    def _only_synthetic(self, task: Task) -> None:
        self.only_mock()
        source = self.parsing.engine.registry.require(task.request["payload"]["source"]["identity"])
        if source["payload"]["ecosystem"] != "synthetic":
            raise ContractError("isolation_required")

    @staticmethod
    def releases(release: Any, lease: str) -> None:
        try:
            payload = release["record"]["payload"]
            fits = (payload["action"], payload["lease"]) == ("release", lease)
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        if not fits:
            raise ContractError("holder_mismatch")

    def _subject(self, task: Task) -> str:
        try:
            image = task.image["record"]["payload"]["digest"]  # only a name here: the runner checks it again
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        parts = {
            "request": task.request["envelope"]["digest"], "image": image, "lease": task.lease,
            "edit": edit_digest(task.edit),
        }
        return "pipeline:task:" + sha256(canonical(parts)).removeprefix("sha256:")

    def _head(self, task: Task) -> Record:
        head = self.records.head(TASK, self._subject(task))
        if head is None:
            raise ContractError("unknown_task")
        return head

    def _write(
        self, previous: Record | None, state: str, reason: str, now: str, *, subject: str | None = None, **changes: Any
    ) -> Record:
        base = previous["payload"] if previous else {
            "schema_version": "1.0.0", "decision": None, "worker_run": None, "parser_run": None, "document": None,
            "change": None, "outcome": None,
        }
        outcome = changes.get("outcome")
        record = seal(
            kind=TASK, subject_id=subject or str(previous and previous["envelope"]["subject"]["id"]),
            payload={**base, **changes, "state": state, "reason": reason}, purpose="evidence",
            actor={"id": "execution:pipeline", "role": "producer"}, policy_epoch=self.records.epoch, created_at=now,
            # Success means that the rehearsal went through. Whether the result is right is for someone else.
            outcome={"succeeded": "NO_DECISION", "failed": "FAIL"}.get(str(outcome), "NOT_APPLICABLE"),
            reasons=[reason], invalidated_by=["base_changed", "decision_revoked", "source_changed"], previous=previous,
        )
        self.records.append(record)
        return record


def edit_digest(edit: Mapping[str, bytes | None]) -> str:
    if any(data is not None and type(data) is not bytes for data in edit.values()):
        raise ContractError("edit_does_not_fit")
    listed = [[path, None if data is None else sha256(data)] for path, data in sorted(edit.items())]
    return sha256(canonical({"edit": listed}))


def _edit_paths(edit: Mapping[str, bytes | None], scopes: list[str]) -> dict[str, bytes | None]:
    paths = {normal(path): data for path, data in edit.items()}
    if not all(any(covers(scope, path) for scope in scopes) for path in paths):
        raise ContractError("path_escape")
    return paths


def apply_edit(worktree: Worktree, edit: Mapping[str, bytes | None]) -> None:
    """Write the edit into the copy. Every path is checked before the first one is written."""
    paths = _edit_paths(edit, worktree.lease["paths"])
    try:
        for path, data in paths.items():
            target = Path(worktree.files, path)
            if data is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    except OSError:
        raise ContractError("edit_does_not_fit") from None
