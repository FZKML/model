"""Open a worktree under a write lease, and turn the change in it into a recorded proposal."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from broker import Broker
from broker.scope import covers
from fzkml_common import ContractError, Record, load, reference, seal
from trust_boundary import Principal, verify_review
from worker import Workspaces

from .evidence import compare, from_worker, weakest
from .protected import OWN_REPOSITORY, is_protected
from .worktree import Change, capture, checkout, dependency_digest

PROPOSAL = "repair.proposal"
WORKTREE = "repair.worktree"
EVIDENCE = "repair.evidence"
EDIT_PROTECTED = "edit_protected_path"
ACCEPT = "accept_patch"


@dataclass(frozen=True)
class Worktree:
    id: str
    lease_id: str
    lease: dict[str, Any]
    workspace: Path

    @property
    def files(self) -> Path:
        """The only directory an editor may be given."""
        return self.workspace / "files"


class Repairs:
    def __init__(
        self, broker: Broker, directory: Path, sources: Mapping[str, Path],
        protected: Mapping[str, tuple[str, ...]] | None = None,
    ) -> None:
        """``sources`` maps repository names to local repositories, which are only read.

        ``protected`` lists further protected paths by repository.
        """
        self.broker = broker
        self.records = broker.store.records
        self.sources = sources
        more = protected or {}
        self.protected = {
            name: (*OWN_REPOSITORY.get(name, ()), *more.get(name, ())) for name in {*OWN_REPOSITORY, *more}
        }
        self.workspaces = Workspaces(directory, broker.store.instance)

    # Worktrees

    def open(self, lease_id: str, now: str) -> Worktree:
        """A clean copy of the lease's base commit. One lease can have one at a time."""
        self.broker.store.refuse_nested()
        lease = self.broker.require_live(lease_id, now)
        if lease["mode"] != "write" or "propose_patch" not in lease["operations"]:
            raise ContractError("operation_not_allowed")
        self._require_base(lease)
        source = self.sources.get(lease["repository"])
        if source is None:
            raise ContractError("unknown_repository")
        subject = "repair:worktree:" + lease_id.rsplit(":", 1)[1]
        previous = self.records.head(WORKTREE, subject)
        if previous and previous["payload"]["state"] == "OPEN":
            raise ContractError("workspace_reused")
        about = {"lease": lease_id, "repository": lease["repository"], "base_sha": lease["base_sha"]}
        self._worktree(subject, previous, about, "OPEN", "opened", now)
        worktree = Worktree(subject, lease_id, lease, self.workspaces.directory / subject.rsplit(":", 1)[1])
        try:
            self.workspaces.create(worktree.workspace.name)
            checkout(source, lease["base_sha"], worktree.workspace)
        except BaseException:
            self.close(worktree, now, "checkout_failed")
            raise
        return worktree

    def close(self, worktree: Worktree, now: str, reason: str = "closed") -> Record:
        """Delete the worktree and return its cleanup receipt. If deleting fails it stays OPEN."""
        try:
            self.workspaces.remove(worktree.workspace)
        except OSError:
            raise ContractError("cleanup_failed") from None
        return self._removed(worktree.id, reason, now)

    def recover(self, now: str) -> list[str]:
        """After an interruption, delete every worktree and close its record."""
        for path in self.workspaces.leftovers():
            try:
                self.workspaces.remove(path)
            except OSError:
                raise ContractError("cleanup_failed") from None
        latest = {item["envelope"]["subject"]["id"]: item for item in self.records.history(WORKTREE)}
        left = [name for name, item in latest.items() if item["payload"]["state"] == "OPEN"]
        for name in left:
            self._removed(name, "interrupted", now)
        return left

    def capture(self, worktree: Worktree) -> Change:
        """What would be proposed now. The agent asks the broker for exactly this digest and paths."""
        change = capture(worktree.workspace, worktree.lease["base_sha"])
        if not change.files:
            raise ContractError("empty_patch")
        for path in change.paths:
            if not any(covers(scope, path) for scope in worktree.lease["paths"]):
                raise ContractError("path_escape")
        return change

    # Proposals

    def submit(
        self, worktree: Worktree, decision: Record, *, before: tuple[bytes, Record], after: tuple[bytes, Record],
        targets: Sequence[str], test_map: Mapping[str, Sequence[str]], limitations: Sequence[str],
        residual_risks: Sequence[str] = (), policy_review: Any = None, now: str,
    ) -> tuple[Record, bytes]:
        """Record one attempt, shown to work or not, and return it with its diff.

        ``before`` and ``after`` are output files of worker runs, each with the run's record.
        Nothing is pushed, merged or applied anywhere.
        """
        self.broker.store.refuse_nested()
        lease = worktree.lease
        change = self.capture(worktree)
        agent = self.broker.authority.principal(lease["agent"])
        review = self._policy_review(change, lease, agent, policy_review, now)
        if set(test_map) != set(change.paths):
            raise ContractError("test_map_incomplete")
        records = [self._evidence(*item) for item in (before, after)]
        runs = [run["envelope"]["digest"] for _, run in (before, after)]
        self._not_revoked(runs, *(record["envelope"]["digest"] for record, _ in records), review)
        grant = self.broker.redeem(decision, operation="propose_patch", subject=change.digest, now=now)
        if grant.lease_id != worktree.lease_id:
            raise ContractError("holder_mismatch")
        if sorted(grant.paths) != change.paths:
            raise ContractError("implicit_change", "paths")
        if len(change.diff) > grant.ceiling["output_bytes"]:
            raise ContractError("exceeds_grant")
        self._require_base(lease)
        old, new = (record["payload"] for record, _ in records)
        reason = compare(
            old, new, base_tree=change.base_tree, new_tree=change.new_tree, targets=list(targets)
        )
        dependencies = [
            dependency_digest(worktree.workspace, tree) for tree in (change.base_tree, change.new_tree)
        ]
        risks = [
            *residual_risks,
            *(f"No test covers {path}" for path in change.paths if not test_map[path]),
            *(["Dependency files changed"] if dependencies[0] != dependencies[1] else []),
        ]
        subject = self._subject(lease)
        previous = self.records.head(PROPOSAL, subject)
        shown = reason == "repair_shown"
        record = seal(
            kind=PROPOSAL, subject_id=subject,
            payload={
                "schema_version": "1.0.0", "task": lease["task"], "lease": worktree.lease_id,
                "decision": decision["envelope"]["digest"], "agent": lease["agent"],
                "repository": lease["repository"], "base_sha": lease["base_sha"],
                "base_tree": change.base_tree, "new_tree": change.new_tree,
                "diff": {"digest": change.digest, "size": len(change.diff)},
                "files": [vars(item) for item in change.files],
                "failure": {"signature": old["failure_signature"], "tests": sorted(targets)},
                "dependencies": {"before": dependencies[0], "after": dependencies[1]},
                "test_map": [{"path": path, "tests": sorted(test_map[path])} for path in change.paths],
                "evidence": {
                    "before": records[0][0]["envelope"]["digest"], "after": records[1][0]["envelope"]["digest"],
                    "runs": runs,
                    "boundary": weakest(records[0][1], records[1][1]),
                },
                "status": "PROPOSED" if shown else "REJECTED", "reason": reason,
                "attempt": previous["payload"]["attempt"] + 1 if previous else 1,
                "limitations": list(limitations), "residual_risks": risks,
                "rollback": [
                    {"step": "discard_proposal", "value": None},
                    {"step": "apply_reverse_diff", "value": change.digest},
                    {"step": "confirm_tree", "value": change.base_tree},
                ],
                "policy_review": review,
            },
            purpose="evidence", actor={"id": "execution:patches", "role": "producer"},
            policy_epoch=self.records.epoch, created_at=now,
            inputs=[
                reference("decision", decision), reference("evidence_before", records[0][0]),
                reference("evidence_after", records[1][0]),
            ],
            outcome="NO_DECISION" if shown else "FAIL", reasons=[reason],
            invalidated_by=["base_changed", "diff_changed", "evidence_changed", "lease_revoked"],
            previous=previous,
        )
        self.records.append(record)
        return record, change.diff

    def approved(self, proposal: Record, review: Any, now: str) -> Principal:
        """Return the independent reviewer whose approval still fits this exact proposal.

        A later attempt, another diff, a moved base or a withdrawn permission voids an earlier approval.
        """
        self.records.require_current(proposal)
        payload = proposal["payload"]
        if proposal["envelope"]["kind"] != PROPOSAL or payload["status"] != "PROPOSED":
            raise ContractError("not_proposed")
        if self.broker.withdrawn(payload["lease"]):
            raise ContractError("revoked")
        evidence = payload["evidence"]
        self._not_revoked(
            evidence["runs"], proposal["envelope"]["digest"], payload["decision"],
            evidence["before"], evidence["after"], payload["policy_review"],
        )
        self._require_base(payload)
        return verify_review(
            self.broker.authority, review, action=ACCEPT, resource=self.resource(proposal),
            apart_from=(self.broker.authority.principal(payload["agent"]),), now=now,
        )

    @staticmethod
    def resource(proposal: Record) -> dict[str, str]:
        return {"id": proposal["envelope"]["subject"]["id"], "digest": proposal["envelope"]["digest"]}

    # Helpers

    @staticmethod
    def _subject(lease: dict[str, Any]) -> str:
        name = f"{lease['repository']}\n{lease['task']}".encode()
        return "repair:" + hashlib.sha256(name).hexdigest()

    def _not_revoked(self, runs: Sequence[str], *items: str | None) -> None:
        """Nothing this proposal rests on was taken back: runs, their images, decisions or reviews."""
        found = [*items, *runs]
        for digest in runs:
            run = self.records.get(digest)
            if run is None:
                raise ContractError("unknown_record")
            found += [run["payload"][name] for name in ("decision", "image", "job")]
        if any(item is not None and self.broker.store.is_revoked(item) for item in found):
            raise ContractError("revoked")

    def _require_base(self, lease: dict[str, Any]) -> None:
        if self.broker.heads(lease["repository"]) != lease["base_sha"]:
            raise ContractError("stale_base")

    def _policy_review(
        self, change: Change, lease: dict[str, Any], agent: Principal, review: Any, now: str
    ) -> str | None:
        more = self.protected.get(lease["repository"], ())
        if not any(is_protected(path, more) for path in change.paths):
            return None
        if review is None:
            raise ContractError("protected_path")
        verify_review(
            self.broker.authority, review, action=EDIT_PROTECTED,
            resource={"id": lease["task"], "digest": change.digest}, apart_from=(agent,), now=now,
        )
        return str(review["record"]["envelope"]["digest"])

    def _evidence(self, output: bytes, run: Record) -> tuple[Record, str]:
        evidence = load(output)
        if evidence["envelope"]["kind"] != EVIDENCE:
            raise ContractError("wrong_record_kind")
        return evidence, from_worker(output, evidence, self.records.get(run["envelope"]["digest"]))

    def _worktree(
        self, subject: str, previous: Record | None, about: dict[str, Any], state: str, reason: str, now: str
    ) -> Record:
        record = seal(
            kind=WORKTREE, subject_id=subject,
            payload={"schema_version": "1.0.0", **about, "state": state, "reason": reason},
            purpose="evidence", actor={"id": "execution:patches", "role": "producer"},
            policy_epoch=self.records.epoch, created_at=now, reasons=[reason], previous=previous,
        )
        self.records.append(record)
        return record

    def _removed(self, subject: str, reason: str, now: str) -> Record:
        previous = self.records.head(WORKTREE, subject)
        if previous is None:
            raise ContractError("unknown_worktree")
        if previous["payload"]["state"] == "REMOVED":
            return previous
        about = {name: previous["payload"][name] for name in ("lease", "repository", "base_sha")}
        return self._worktree(subject, previous, about, "REMOVED", reason, now)
