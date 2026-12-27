"""Open a worktree under a write lease, and turn the change in it into a recorded proposal."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from broker import Broker, Grant
from broker.scope import covers
from fzkml_common import ContractError, Ledger, Record, load, reference, seal
from trust_boundary import Principal, verify_review
from worker import Workspaces

from .evidence import compare, compare_old_tests, compare_unchanged, from_worker, weakest
from .plan import check_plan
from .protected import OWN_REPOSITORY, is_protected
from .tests_changed import touched, weakened, with_new_tests, with_old_tests
from .worktree import Change, capture, checkout, dependency_digest, is_dependency

PROPOSAL = "repair.proposal"
WORKTREE = "repair.worktree"
EVIDENCE = "repair.evidence"
EDIT_PROTECTED = "edit_protected_path"
ACCEPT = "accept_patch"
_SHOWN = {
    "repair": "repair_shown", "feature": "feature_shown", "refactor": "refactor_shown",
    "documentation": "no_code_changed", "dependency_update": "dependency_update_shown",
}
"""What a proposal of each kind says once everything that its kind needs was shown."""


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


def still_in(records: Ledger, kind: str, states: Sequence[str]) -> list[Record]:
    """The latest record of every subject that is in one of these states.

    The query only says where to look, so that a long history costs little. Each record that is found is verified.
    """
    rows = records.db.execute(
        # With one max() SQLite takes the other columns from that same row. A second aggregate would break that.
        "SELECT subject, max(seq) AS last, json_extract(CAST(body AS TEXT), '$.payload.state') FROM records"
        " WHERE kind = ? GROUP BY subject ORDER BY last", (kind,)
    ).fetchall()
    heads = [records.head(kind, subject) for subject, _, state in rows if state in states]
    return [head for head in heads if head is not None and head["payload"]["state"] in states]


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
        left = [str(item["envelope"]["subject"]["id"]) for item in still_in(self.records, WORKTREE, ("OPEN",))]
        for name in left:
            self._removed(name, "interrupted", now)
        # A proposal is written in one process that is gone now. Whatever it did not finish will never be.
        for decision in self.broker.unfinished("propose_patch"):
            self.broker.settle(decision, outcome="interrupted", used=None, now=now)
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

    def old_tests_tree(self, worktree: Worktree) -> str:
        """The tree to test as well if the change touches existing tests: new code, tests as they were."""
        return with_old_tests(worktree.workspace, self.capture(worktree))

    def new_tests_tree(self, worktree: Worktree) -> str:
        """The tree to test first for a feature: old code, new tests. The new tests must fail on it."""
        return with_new_tests(worktree.workspace, self.capture(worktree))

    def abandon(self, worktree: Worktree, release: Any, now: str) -> Record:
        """Give up a repair: void its proposal, end the lease and delete the copy. Can be repeated.

        ``release`` is the order of the lease holder, or of governance, that ends the lease. It may be
        None if the lease already ended. The source repository was never changed, so nothing is undone there.
        """
        self.broker.store.refuse_nested()
        if release is None:
            try:
                self.broker.require_live(worktree.lease_id, now)
            except ContractError:
                pass
            else:
                raise ContractError("lease_still_held")
        else:
            try:
                target = release["record"]["payload"]["lease"]
            except (KeyError, TypeError):
                raise ContractError("schema_violation") from None
            if target != worktree.lease_id:
                raise ContractError("holder_mismatch")
            self.broker.order(release, now)
        self.withdraw(worktree.lease_id, now)
        return self.close(worktree, now, "abandoned")

    def withdraw(self, lease_id: str, now: str) -> None:
        """Void the proposal made under a lease that has ended, if there is one. Can be repeated.

        Needs no worktree, so that it still works after an interruption.
        """
        try:
            self.broker.require_live(lease_id, now)
        except ContractError as error:
            if error.code == "unknown_lease":
                raise
        else:
            raise ContractError("lease_still_held")
        for subject in {item["envelope"]["subject"]["id"] for item in self.records.find(PROPOSAL, "lease", lease_id)}:
            previous = self.records.head(PROPOSAL, subject)
            # A later attempt under another lease is not ours to withdraw.
            if previous is None or (previous["payload"]["lease"], previous["payload"]["status"]) != (lease_id, "PROPOSED"):
                continue
            self.records.append(seal(
                kind=PROPOSAL, subject_id=previous["envelope"]["subject"]["id"],
                # A proposal from before version 1.1.0 did not say what it did to tests. Nor do we.
                payload={
                    "tests": None, "plan": None, "kind": "repair", **previous["payload"], "schema_version": "1.2.0",
                    "status": "WITHDRAWN", "reason": "abandoned",
                },
                purpose="evidence", actor={"id": "execution:patches", "role": "producer"},
                policy_epoch=self.records.epoch, created_at=now, reasons=["abandoned"], previous=previous,
            ))

    # Proposals

    def submit(
        self, worktree: Worktree, decision: Record, *, before: tuple[bytes, Record] | None,
        after: tuple[bytes, Record] | None, targets: Sequence[str], test_map: Mapping[str, Sequence[str]], limitations: Sequence[str],
        residual_risks: Sequence[str] = (), policy_review: Any = None, now: str,
        original: tuple[bytes, Record] | None = None, plan: Record | None = None,
    ) -> tuple[Record, bytes]:
        """Record one attempt, shown to work or not, and return it with its diff.

        ``plan`` decides the kind of work. Without one it is a repair. ``before`` and ``after`` are output files of
        worker runs, each with the run's record. For a feature, ``before`` is a run on ``new_tests_tree``.
        Documentation has neither. ``targets`` are the tests that failed before, for a repair or a feature.
        ``original`` is a run on ``old_tests_tree``, needed if the change touches existing tests.
        Nothing is pushed, merged or applied anywhere.
        """
        self.broker.store.refuse_nested()
        lease = worktree.lease
        change = self.capture(worktree)
        agent = self.broker.authority.principal(lease["agent"])
        found, touches = weakened(worktree.workspace, change), touched(change)
        review = self._policy_review(
            change, lease, agent, policy_review, bool(touches) or any(map(is_dependency, change.paths)), now
        )
        if plan is not None:
            self.records.require_current(plan)
            check_plan(plan, change, lease)
        kind = plan["payload"]["kind"] if plan else "repair"
        if set(test_map) != set(change.paths):
            raise ContractError("test_map_incomplete")
        if (before is None, after is None) != (kind == "documentation",) * 2 or bool(targets) != (
            kind in ("repair", "feature")
        ):
            raise ContractError("evidence_does_not_fit_kind")
        given = [item for item in (before, after, original if touches else None) if item]
        start = with_new_tests(worktree.workspace, change) if kind == "feature" else change.base_tree
        records = [self._evidence(*item) for item in given]
        runs = [run["envelope"]["digest"] for _, run in given]
        self._not_revoked(
            runs, *(record["envelope"]["digest"] for record, _ in records), review,
            plan["envelope"]["digest"] if plan else None,
        )
        old_tests = None
        if len(records) > 2:
            tree = with_old_tests(worktree.workspace, change)
            old_tests = {
                "tree": tree, "evidence": records[2][0]["envelope"]["digest"], "run": runs[2],
                "result": compare_old_tests(
                    records[0][0]["payload"], records[2][0]["payload"], base_tree=start, tree=tree,
                    # The old tests know nothing about a new feature.
                    targets=list(targets) if kind == "repair" else [],
                ),
            }
        grant = self.broker.redeem(
            decision, operation="propose_patch", subject=change.digest, now=now, tracked=True
        )
        outcome = "failed"
        try:
            record = self._propose(
                worktree, change, grant, records, runs, agent_decision=decision, targets=targets, test_map=test_map,
                limitations=limitations, residual_risks=residual_risks, review=review, plan=plan, kind=kind, start=start,
                found=found,
                touches=touches, old_tests=old_tests, now=now,
            )
            outcome = "completed"
        finally:
            self.broker.settle(grant.decision, outcome=outcome, used=None, now=now)
        return record, change.diff

    def _propose(
        self, worktree: Worktree, change: Change, grant: Grant, records: list[tuple[Record, str]], runs: list[str], *,
        agent_decision: Record, targets: Sequence[str], test_map: Mapping[str, Sequence[str]],
        limitations: Sequence[str], residual_risks: Sequence[str], review: str | None, plan: Record | None,
        kind: str, start: str, found: list[dict[str, Any]], touches: list[str], old_tests: dict[str, Any] | None, now: str,
    ) -> Record:
        lease, decision = worktree.lease, agent_decision
        if grant.lease_id != worktree.lease_id:
            raise ContractError("holder_mismatch")
        if sorted(grant.paths) != change.paths:
            raise ContractError("implicit_change", "paths")
        if len(change.diff) > grant.ceiling["output_bytes"]:
            raise ContractError("exceeds_grant")
        self._require_base(lease)
        runs_shown = [record["payload"] for record, _ in records[:2]]
        if kind == "documentation":  # its plan allows nothing else, and the change is the planned one
            reason = "no_regression"
        elif kind in ("repair", "feature"):
            reason = compare(*runs_shown, base_tree=start, new_tree=change.new_tree, targets=list(targets))
        else:
            reason = compare_unchanged(
                *runs_shown, base_tree=start, new_tree=change.new_tree, exactly=kind == "refactor"
            )
        fine = reason in ("repair_shown", "no_regression")
        if fine and touches:
            result = old_tests["result"] if old_tests else "old_tests_not_run"
            if result not in ("held", "regression", "failure_remains"):
                fine, reason = False, result
            elif review is None and (found or result != "held"):
                fine, reason = False, "tests_weakened"
        dependencies = [
            dependency_digest(worktree.workspace, tree) for tree in (change.base_tree, change.new_tree)
        ]
        # Tests cannot say where a dependency comes from or what its licence is. A person has to.
        if fine and dependencies[0] != dependencies[1] and review is None:
            fine, reason = False, "dependency_not_reviewed"
        if fine:
            reason = _SHOWN[kind]
        risks = [
            *residual_risks,
            *(f"No test covers {path}" for path in change.paths if not test_map[path]),
            *(f"Existing tests changed in {path}" for path in touches),
            *(["Dependency files changed. Their source and licence rest on the review"] if dependencies[0] != dependencies[1] else []),
        ]
        subject = self._subject(lease)
        previous = self.records.head(PROPOSAL, subject)
        record = seal(
            kind=PROPOSAL, subject_id=subject,
            payload={
                "schema_version": "1.2.0", "kind": kind, "task": lease["task"], "lease": worktree.lease_id,
                "decision": decision["envelope"]["digest"], "agent": lease["agent"],
                "repository": lease["repository"], "base_sha": lease["base_sha"],
                "base_tree": change.base_tree, "new_tree": change.new_tree,
                "diff": {"digest": change.digest, "size": len(change.diff)},
                "files": [vars(item) for item in change.files],
                "failure": {
                    "signature": runs_shown[0]["failure_signature"], "tests": sorted(targets),
                } if targets else None,
                "dependencies": {"before": dependencies[0], "after": dependencies[1]},
                "test_map": [{"path": path, "tests": sorted(test_map[path])} for path in change.paths],
                "evidence": {
                    "before": records[0][0]["envelope"]["digest"], "after": records[1][0]["envelope"]["digest"],
                    "runs": runs[:2],
                    "boundary": weakest(*(boundary for _, boundary in records)),
                } if records else None,
                "tests": {"findings": found, "original": old_tests},
                "plan": plan["envelope"]["digest"] if plan else None,
                "status": "PROPOSED" if fine else "REJECTED", "reason": reason,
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
                reference("decision", decision),
                *(reference(role, record) for role, (record, _) in zip(
                    ("evidence_before", "evidence_after"), records, strict=False)),
            ],
            outcome="NO_DECISION" if fine else "FAIL", reasons=[reason],
            invalidated_by=["base_changed", "diff_changed", "evidence_changed", "lease_revoked"],
            previous=previous,
        )
        self.records.append(record)
        return record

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
        evidence = payload["evidence"] or {"runs": [], "before": None, "after": None}
        old_tests = payload["tests"]["original"] if payload.get("tests") else None
        self._not_revoked(
            [*evidence["runs"], *([old_tests["run"]] if old_tests else [])], proposal["envelope"]["digest"],
            payload["decision"], evidence["before"], evidence["after"], payload["policy_review"], payload.get("plan"),
            old_tests["evidence"] if old_tests else None,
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
        self, change: Change, lease: dict[str, Any], agent: Principal, review: Any, needed: bool, now: str
    ) -> str | None:
        more = self.protected.get(lease["repository"], ())
        protected = any(is_protected(path, more) for path in change.paths)
        if review is None and protected:
            raise ContractError("protected_path")
        # Tests decide what counts as repaired, and no test judges a dependency. A review of this exact diff covers both.
        if review is None or not (protected or needed):
            return None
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
