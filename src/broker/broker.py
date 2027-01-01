"""Grant, use and end task leases.

A lease exists only because governance issued a capability for one exact proposal. Live
state is kept in the governance store, so restoring an old product ledger revives nothing.
"""

import hashlib
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify
from fzkml_common.ledger import refuse_nested
from trust_boundary import Gate, Principal
from trust_boundary.gate import HOLDER

from .scope import ROLES, UNITS, check, check_child, covers, normal, overlap

PROPOSAL, LEASE, ACTION, ORDER, DECISION, SETTLEMENT, AUDIT = (
    f"task.{name}"
    for name in ("proposal", "lease", "action", "order", "decision", "settlement", "audit")
)
MAX_TTL_SECONDS = 1800
STALL_SECONDS = 120
"""A tracked executor that is silent for longer has lost its permission."""
MAX_CHILDREN = 32
_OUTCOMES = ("completed", "failed", "cancelled", "interrupted")
_CANCELLERS = ("security_owner", "policy_owner", "capability_issuer")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS task_leases (
  lease TEXT PRIMARY KEY,
  task TEXT NOT NULL,
  repository TEXT NOT NULL,
  agent TEXT NOT NULL,
  controller TEXT NOT NULL,
  writer INTEGER NOT NULL,
  capability TEXT NOT NULL,
  parent TEXT,
  epoch INTEGER NOT NULL,
  expires_at TEXT NOT NULL,
  state TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS task_usage (
  lease TEXT NOT NULL, unit TEXT NOT NULL, used INTEGER NOT NULL, PRIMARY KEY (lease, unit)
) STRICT;
CREATE TABLE IF NOT EXISTS task_nonces (
  lease TEXT NOT NULL, nonce TEXT NOT NULL, PRIMARY KEY (lease, nonce)
) STRICT;
CREATE TABLE IF NOT EXISTS task_basis (
  lease TEXT NOT NULL, item TEXT NOT NULL, PRIMARY KEY (lease, item)
) STRICT;
CREATE TABLE IF NOT EXISTS task_running (
  decision TEXT PRIMARY KEY, lease TEXT NOT NULL, seen_at TEXT NOT NULL,
  settled INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE TRIGGER IF NOT EXISTS task_running_settle_once BEFORE UPDATE ON task_running
  WHEN old.settled = 1 BEGIN SELECT RAISE(ABORT, 'already settled'); END;
CREATE TRIGGER IF NOT EXISTS task_leases_end_once BEFORE UPDATE ON task_leases
  WHEN OLD.state NOT IN ('PENDING', 'ACTIVE') OR NEW.state = 'PENDING' OR NEW.lease <> OLD.lease
  BEGIN SELECT RAISE(ABORT, 'ended leases stay ended'); END;
CREATE TRIGGER IF NOT EXISTS task_leases_no_delete BEFORE DELETE ON task_leases
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS task_basis_no_delete BEFORE DELETE ON task_basis
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS task_nonces_no_delete BEFORE DELETE ON task_nonces
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    receipt: Record
    lease: Record | None = None


@dataclass(frozen=True)
class Grant:
    """One permitted action, handed once to whoever executes it."""

    decision: str
    lease_id: str
    lease: dict[str, Any]
    paths: tuple[str, ...]
    ceiling: dict[str, int]


class Broker:
    def __init__(self, gate: Gate, heads: Callable[[str], str | None]) -> None:
        """``heads`` returns the current commit of a known repository, or None."""
        self.gate = gate
        self.store = gate.store
        self.ledger = gate.ledger
        self.authority = gate.authority
        self.heads = heads
        self.store.db.executescript(_SCHEMA)

    # Granting

    def acquire(self, proposal: Any, request: Any, capability: Any, now: str) -> Decision:
        """Turn a proposal into a lease if governance issued a capability for exactly it.

        The proposal carries no authority, whoever wrote it. ``request`` and ``capability``
        are the statements the gate checks for the ``run_task`` crossing.
        """
        self._refuse_nested()
        lease: Record | None = None
        try:
            parse_time(now)
            caller = self.authority.verify(request, kind="trust.request", role=HOLDER, now=now)
            self._bound(proposal, request, caller, now)
            # First look, so a hopeless proposal does not cost the capability.
            with self.store.transaction():
                self._admissible(proposal["payload"], caller, now)
            crossing = self.gate.check(request, capability, now=now)
            if not crossing.allowed:
                raise ContractError(crossing.reason)
            with self.store.transaction():
                self._require_open()
                self._admissible(proposal["payload"], caller, now)
                lease = self._grant(proposal, request, capability, caller, now)
            reason = "lease_granted"
        except ContractError as error:
            reason = error.code
        receipt = self._record(
            now, "acquire_lease", reason, lease is not None,
            lease=lease["envelope"]["subject"]["id"] if lease else None,
            paths=lease["payload"]["paths"] if lease else None,
        )
        if lease is not None:
            # Only now, so that a crash before the receipt leaves a lease that permits nothing.
            with self.store.transaction():
                self.store.db.execute(
                    "UPDATE task_leases SET state = 'ACTIVE' WHERE lease = ? AND state = 'PENDING'",
                    (lease["envelope"]["subject"]["id"],),
                )
        return Decision(lease is not None, reason, receipt, lease)

    def _bound(self, proposal: Any, request: Any, caller: Principal, now: str) -> None:
        verify(proposal)
        envelope, scope = proposal["envelope"], proposal["payload"]
        if envelope["kind"] != PROPOSAL:
            raise ContractError("wrong_record_kind")
        wanted = request["record"]["payload"]
        if wanted["action"] != "run_task":
            raise ContractError("action_mismatch")
        if wanted["resource"] != {"id": scope["task"], "digest": envelope["digest"]}:
            raise ContractError("resource_mismatch")
        if scope["agent"] != caller.id:
            raise ContractError("holder_mismatch")
        # One credential serves one duty, so a writer cannot also review.
        if caller.roles & ROLES != {scope["role"]}:
            raise ContractError("role_not_held")
        limit = parse_time(now) + timedelta(seconds=MAX_TTL_SECONDS)
        if not now < scope["expires_at"] <= limit.strftime("%Y-%m-%dT%H:%M:%SZ"):
            raise ContractError("lifetime_exceeded")
        check(scope)

    def _admissible(self, scope: dict[str, Any], caller: Principal, now: str) -> None:
        head = self.heads(scope["repository"])
        if head is None:
            raise ContractError("unknown_repository")
        writer = scope["mode"] == "write"
        # Reading an older commit is harmless. Writing on one is not.
        if writer and head != scope["base_sha"]:
            raise ContractError("stale_base")
        rows = self._rows(
            "SELECT * FROM task_leases WHERE task = ? AND controller = ?",
            scope["task"], caller.controller,
        )
        duties = {self._scope(row["lease"])["role"] == "specialist" for row in rows}
        if duties - {scope["role"] == "specialist"}:
            raise ContractError("duties_not_separate")
        if writer:
            for row in self._rows(
                "SELECT * FROM task_leases WHERE repository = ? AND writer = 1 AND"
                " (state IN ('PENDING', 'ACTIVE') OR lease IN"
                "  (SELECT lease FROM task_running WHERE settled = 0))",
                scope["repository"],
            ):
                live = self._ended(row, now) in (None, "lease_pending")
                # The permission is gone, but nobody has said that the executor stopped. Time does not say it either.
                draining = bool(self._running(row["lease"]))
                if (live or draining) and any(
                    overlap(mine, theirs)
                    for mine in scope["paths"] for theirs in self._scope(row["lease"])["paths"]
                ):
                    raise ContractError("writer_conflict" if live else "writer_draining")
        if scope["parent"] is not None:
            parent = self._row(scope["parent"])
            reason = self._ended(parent, now)
            if reason:
                raise ContractError(reason)
            check_child(scope, self._scope(scope["parent"]))
            children = self._rows("SELECT * FROM task_leases WHERE parent = ?", scope["parent"])
            if len(children) >= MAX_CHILDREN:
                raise ContractError("exceeds_parent")
            if self._short(scope["parent"], scope["budget"]):
                raise ContractError("exceeds_parent")

    def _grant(
        self, proposal: Record, request: Any, statement: Any, caller: Principal, now: str
    ) -> Record:
        capability = statement["record"]
        scope = proposal["payload"]
        lease = "lease:" + proposal["envelope"]["digest"].removeprefix("sha256:")
        if self.store.records.head(LEASE, lease):
            raise ContractError("proposal_replayed")
        record = seal(
            kind=LEASE,
            subject_id=lease,
            payload={
                **scope, "proposal": proposal["envelope"]["digest"],
                "capability": capability["envelope"]["digest"],
                "state": "ACTIVE", "reason": "lease_granted", "used": dict.fromkeys(UNITS, 0),
            },
            purpose="governance",
            actor={"id": "governance:broker", "role": "broker"},
            policy_epoch=self.store.epoch,
            created_at=now,
            inputs=[reference("proposal", proposal), reference("capability", capability)],
            outcome="ALLOW",
            reasons=["lease_granted"],
            invalidated_by=[
                "base_changed", "capability_revoked", "expired", "parent_ended", "policy_epoch_advanced",
            ],
        )
        self.store.records.append(record)
        self.store.db.execute(
            "INSERT INTO task_leases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')",
            (
                lease, scope["task"], scope["repository"], caller.id, caller.controller,
                int(scope["mode"] == "write"), capability["envelope"]["digest"], scope["parent"],
                self.store.epoch, scope["expires_at"],
            ),
        )
        self._rests_on(
            lease, caller.id, capability["envelope"]["actor"]["id"],
            f"key:{request['auth']['key_id']}", f"key:{statement['auth']['key_id']}",
            *(item["envelope"]["digest"] for item in (record, proposal, request["record"], capability)),
        )
        # A child spends its parent's budget, so splitting work cannot enlarge it.
        if scope["parent"] is not None:
            self._reserve(scope["parent"], scope["budget"])
        return record

    # Using

    def authorize(self, statement: Any, now: str) -> Decision:
        """Decide one action by the holder of a lease, and reserve its whole ceiling."""
        self._refuse_nested()
        lease: str | None = None
        action: dict[str, Any] | None = None
        try:
            parse_time(now)
            agent = self.authority.verify(statement, kind=ACTION, role=HOLDER, now=now)
            action = statement["record"]["payload"]
            with self.store.transaction():
                row = self._row(action["lease"])
                if row["agent"] != agent.id:
                    raise ContractError("holder_mismatch")
                lease = row["lease"]
                self._require_open()
                if statement["record"]["envelope"]["policy_epoch"] != self.store.epoch:
                    raise ContractError("stale_policy_epoch")
                self._permit(row, action, now)
                exhausted = self._short(row["lease"], action["ceiling"])
                if exhausted:
                    self._end(row["lease"], "EXHAUSTED", "budget_exhausted", now)
                else:
                    self._reserve(row["lease"], action["ceiling"])
                    self._rests_on(row["lease"], f"key:{statement['auth']['key_id']}")
            reason = "budget_exhausted" if exhausted else "within_lease"
        except ContractError as error:
            reason = error.code
        allowed = reason == "within_lease"
        receipt = self._record(
            now, action["operation"] if action else None, reason, allowed, lease=lease,
            paths=action["paths"] if action and allowed else None,
            subject=action["subject"] if action and allowed else None,
            reserved=action["ceiling"] if action and allowed else None,
        )
        return Decision(allowed, reason, receipt)

    def _permit(self, row: sqlite3.Row, action: dict[str, Any], now: str) -> None:
        reason = self._ended(row, now)
        if reason:
            raise ContractError(reason)
        scope = self._scope(row["lease"])
        if action["operation"] not in scope["operations"]:
            raise ContractError("operation_not_allowed")
        for path in action["paths"]:
            if not any(covers(allowed, normal(path)) for allowed in scope["paths"]):
                raise ContractError("path_escape")
        if action["operation"] in ("read_files", "search_index", "propose_patch") and not action["paths"]:
            raise ContractError("path_missing")
        if action["operation"] in ("run_worker", "request_inference", "propose_patch") and (
            action["subject"] is None
        ):
            raise ContractError("subject_missing")
        self._require_writable_base(scope)
        if action["ceiling"]["actions"] < 1:
            raise ContractError("budget_not_declared")
        used = self.store.db.execute(
            "INSERT OR IGNORE INTO task_nonces VALUES (?, ?)", (row["lease"], action["nonce"])
        )
        if used.rowcount != 1:
            raise ContractError("nonce_replayed")

    def redeem(
        self, receipt: Record, *, operation: str, subject: str | None, now: str, tracked: bool = False
    ) -> Grant:
        """For executors: exchange an allowed decision, once, for what it permits.

        The executor must keep within ``ceiling`` and call ``require_live`` before each step.
        A ``tracked`` executor calls ``alive`` instead, and ``settle`` once it has stopped.
        """
        self._refuse_nested()
        parse_time(now)
        verify(receipt)
        with self.store.transaction():
            stored = self.ledger.get(receipt["envelope"]["digest"])
            if stored is None or stored != receipt or stored["envelope"]["kind"] != DECISION:
                raise ContractError("unknown_decision")
            decision = stored["payload"]
            if not decision["allowed"] or decision["reserved"] is None:
                raise ContractError("decision_denied")
            if decision["operation"] != operation:
                raise ContractError("operation_mismatch")
            if decision["subject"] != subject:
                raise ContractError("resource_mismatch")
            if stored["envelope"]["created_at"] > now:
                raise ContractError("issued_in_future")
            if self.store.is_revoked(stored["envelope"]["digest"]):
                raise ContractError("revoked")
            scope = self.require_live(decision["lease"], now)
            self._require_writable_base(scope)
            self.store.spend(stored["envelope"]["digest"])
            if tracked:
                self.store.db.execute(
                    "INSERT INTO task_running (decision, lease, seen_at) VALUES (?, ?, ?)",
                    (stored["envelope"]["digest"], decision["lease"], now),
                )
        return Grant(stored["envelope"]["digest"], decision["lease"], scope, tuple(decision["paths"]), decision["reserved"])

    def require_live(self, lease: str, now: str) -> dict[str, Any]:
        """Return the lease's scope if it is in force at this moment, or raise the reason."""
        parse_time(now)
        with self.store.transaction():
            self._require_open()
            reason = self._ended(self._row(lease), now)
            if reason:
                raise ContractError(reason)
            return self._scope(lease)

    def alive(self, decision: str, now: str) -> dict[str, Any]:
        """``require_live`` for a tracked executor, which also shows that it still runs.

        One that was silent for too long is refused when it wakes up, because by then
        someone else may have been told that its work stopped.
        """
        parse_time(now)
        with self.store.transaction():
            row = self._run(decision)
            if row["settled"]:
                raise ContractError("already_settled")
            if now < row["seen_at"]:
                raise ContractError("clock_moved_back")
            if self.store.is_revoked(decision):
                raise ContractError("revoked")
            scope = self.require_live(row["lease"], now)
            self._require_writable_base(scope)
            self.store.db.execute("UPDATE task_running SET seen_at = ? WHERE decision = ?", (now, decision))
            return scope

    def _require_writable_base(self, scope: dict[str, Any]) -> None:
        if scope["mode"] == "write" and self.heads(scope["repository"]) != scope["base_sha"]:
            raise ContractError("stale_base")

    def unsettled(self, decision: str) -> bool:
        """True if a tracked executor took this decision and has not reported that it stopped."""
        with self.store.transaction():
            return any(not row["settled"] for row in self._rows(
                "SELECT settled FROM task_running WHERE decision = ?", decision
            ))

    def unfinished(self, operation: str) -> list[str]:
        """Decisions for this operation whose tracked executor has not reported that it stopped."""
        with self.store.transaction():
            rows = self._rows("SELECT decision FROM task_running WHERE settled = 0 ORDER BY decision")
            receipts = [(row["decision"], self.ledger.get(row["decision"])) for row in rows]
            return [name for name, receipt in receipts if receipt and receipt["payload"]["operation"] == operation]

    def settle(self, decision: str, *, outcome: str, used: dict[str, int] | None, now: str) -> Record:
        """For tracked executors: nothing of this action runs any more, and this is what it used.

        Accepted whatever happened to the lease, because it only frees something. ``used`` is
        None if it is not known. Nothing is refunded, and using more than the ceiling ends the lease.
        """
        self._refuse_nested()
        parse_time(now)
        return self._settle(decision, outcome, used, now)

    def _settle(
        self, decision: str, outcome: str, used: dict[str, int] | None, now: str, order: Record | None = None
    ) -> Record:
        """``order`` is governance's word that the executor stopped, if the executor did not say so itself."""
        with self.store.transaction():
            row = self._run(decision)
            subject = "task:settlement:" + decision.removeprefix("sha256:")
            if row["settled"]:
                done = self.store.records.head(SETTLEMENT, subject)
                if done is None or (done["payload"]["outcome"], done["payload"]["used"]) != (outcome, used):
                    raise ContractError("already_settled")
                return done
            if now < row["seen_at"]:
                raise ContractError("clock_moved_back")
            reserved = self._reserved(decision)
            # Without the receipt nobody can say what was allowed. Governance can still free the paths.
            if reserved is None and order is None:
                raise ContractError("unknown_decision")
            over = used is not None and reserved is not None and any(
                used.get(unit, 0) > reserved[unit] for unit in UNITS
            )
            permission = "revoked" if self.store.is_revoked(decision) else (
                self._ended(self._row(row["lease"]), now) or "in_force"
            )
            record = seal(
                kind=SETTLEMENT, subject_id=subject,
                payload={
                    "schema_version": "1.1.0", "decision": decision, "lease": row["lease"],
                    "outcome": outcome, "stated_by": "governance" if order else "executor", "permission": permission, "reserved": reserved, "used": used,
                    "within_ceiling": None if used is None else not over,
                },
                purpose="governance", actor={"id": "governance:broker", "role": "broker"},
                policy_epoch=self.store.epoch, created_at=now, reasons=[outcome],
                inputs=[reference("order", order)] if order else [],
            )
            self.store.records.append(record)
            self.store.db.execute("UPDATE task_running SET settled = 1 WHERE decision = ?", (decision,))
            if over:
                self._end(row["lease"], "REVOKED", "ceiling_exceeded", now)
        return record

    def withdrawn(self, lease: str) -> bool:
        """True if governance took this permission back, by revoking or cancelling it or a parent.

        For judging finished work. A lease that ran out, was used up or was given back is not withdrawn.
        """
        with self.store.transaction():
            name: str | None = lease
            while name is not None:
                row = self._row(name)
                if row["state"] == "CANCELLED" or self._basis_revoked(name):
                    return True
                name = row["parent"]
            return False

    # Ending

    def order(self, statement: Any, now: str) -> Record:
        """End a lease and everything under it. An old policy epoch does not matter here.

        ``confirm_stopped`` settles the executors of a lease that already ended, on governance's word alone.
        """
        self._refuse_nested()
        principal, role = self._order_signer(statement, now)
        wanted = statement["record"]["payload"]
        with self.store.transaction():
            row = self._row(wanted["lease"])
            if wanted["action"] == "release":
                self._require_release_holder(row, principal, role)
                self._end(row["lease"], "RELEASED", "released_by_holder", now)
            else:
                if role not in _CANCELLERS or principal.plane != "governance":
                    raise ContractError("role_not_held")
                if wanted["action"] == "confirm_stopped":
                    self._confirm(row, statement["record"], now)
                else:
                    self._end(row["lease"], "CANCELLED", "cancelled_by_governance", now)
            return self._latest(row["lease"])

    def check_release(self, statement: Any, lease: str, now: str) -> None:
        """Check a release order before work begins, without releasing the lease."""
        self._refuse_nested()
        principal, role = self._order_signer(statement, now)
        wanted = statement["record"]["payload"]
        if (wanted["action"], wanted["lease"]) != ("release", lease):
            raise ContractError("holder_mismatch")
        with self.store.transaction():
            self._require_release_holder(self._row(lease), principal, role)

    def _order_signer(self, statement: Any, now: str) -> tuple[Principal, str]:
        try:
            role = str(statement["record"]["envelope"]["actor"]["role"])
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        return self.authority.verify(statement, kind=ORDER, role=role, now=now), role

    @staticmethod
    def _require_release_holder(row: sqlite3.Row, principal: Principal, role: str) -> None:
        if role != HOLDER or principal.id != row["agent"]:
            raise ContractError("holder_mismatch")

    def _confirm(self, row: sqlite3.Row, order: Record, now: str) -> None:
        reason = self._ended(row, now)
        if reason in (None, "lease_pending"):
            raise ContractError("lease_still_held")
        # A stalled lease would otherwise come back to life once its silent executor is settled.
        self._end(row["lease"], "EXPIRED" if reason == "lease_expired" else "REVOKED", str(reason), now)
        for run in self._running(row["lease"]):
            self._settle(run["decision"], "interrupted", None, now, order)

    def sweep(self, now: str) -> list[str]:
        """Write down leases that already ended by themselves. Nothing depends on this running."""
        self._refuse_nested()
        parse_time(now)
        ended = []
        with self.store.transaction():
            for row in self._rows("SELECT * FROM task_leases WHERE state IN ('PENDING', 'ACTIVE') ORDER BY rowid"):
                reason = self._ended(self._row(row["lease"]), now)
                if reason and reason not in ("lease_ended", "lease_pending"):
                    state = "EXPIRED" if reason == "lease_expired" else "REVOKED"
                    self._end(row["lease"], state, reason, now)
                    ended.append(row["lease"])
        return ended

    def _end(self, lease: str, state: str, reason: str, now: str) -> None:
        if self._row(lease)["state"] in ("PENDING", "ACTIVE"):
            self.store.db.execute("UPDATE task_leases SET state = ? WHERE lease = ?", (state, lease))
            previous = self._latest(lease)
            self.store.records.append(seal(
                kind=LEASE,
                subject_id=lease,
                payload={
                    **previous["payload"], "state": state, "reason": reason, "used": self._used(lease),
                },
                purpose="governance",
                actor={"id": "governance:broker", "role": "broker"},
                policy_epoch=self.store.epoch,
                created_at=now,
                outcome="DENY",
                reasons=[reason],
                previous=previous,
            ))
        for child in self._rows(
            "SELECT * FROM task_leases WHERE parent = ? AND state IN ('PENDING', 'ACTIVE')", lease
        ):
            self._end(child["lease"], "REVOKED", "parent_ended", now)

    # Looking back

    def audit(self, task: str, now: str) -> Record:
        """One receipt for everything the broker did for a task. It names no path and no subject."""
        self._refuse_nested()
        parse_time(now)
        with self.store.transaction():
            rows = self._rows("SELECT * FROM task_leases WHERE task = ? ORDER BY rowid", task)
            if not rows:
                raise ContractError("unknown_task")
            names = {row["lease"] for row in rows}
            decided = [
                item for item in self.ledger.history(DECISION) if item["payload"]["lease"] in names
            ]
            runs = [run for name in sorted(names) for run in self._rows(
                "SELECT * FROM task_running WHERE lease = ? ORDER BY decision", name
            )]
            leases = []
            for row in rows:
                scope, used = self._scope(row["lease"]), self._used(row["lease"])
                receipts = [item["payload"]["reserved"] for item in decided
                            if item["payload"]["lease"] == row["lease"] and item["payload"]["reserved"]]
                children = [self._scope(child["lease"])["budget"] for child in rows
                            if child["parent"] == row["lease"]]
                leases.append({
                    "lease": row["lease"], "agent": row["agent"], "role": scope["role"],
                    "mode": scope["mode"], "base_sha": scope["base_sha"], "parent": row["parent"],
                    "state": row["state"], "reason": self._ended(row, now) or "in_force",
                    "ended_by": None if row["state"] in ("PENDING", "ACTIVE") else scope["reason"],
                    "budget": scope["budget"], "used": used,
                    # Everything taken from a budget must have a receipt or a child to show for it.
                    "accounted": used == {
                        unit: sum(part[unit] for part in (*receipts, *children)) for unit in UNITS
                    },
                })
            counts = Counter(
                (item["payload"]["operation"] or "unknown", item["payload"]["reason"], item["payload"]["allowed"])
                for item in decided
            )
            ended = Counter(
                self._settlement(run["decision"])["payload"]["outcome"] for run in runs if run["settled"]
            )
            open_runs = sum(not run["settled"] for run in runs)
            accounted = all(lease["accounted"] for lease in leases)
            finished = not open_runs and all(
                lease["state"] not in ("PENDING", "ACTIVE") for lease in leases
            )
            epoch = self.ledger.epoch
        reason = "receipt_missing" if not accounted else "task_ended" if finished else "task_open"
        subject = "task:audit:" + hashlib.sha256(task.encode()).hexdigest()
        with self.ledger.transaction():
            record = seal(
                kind=AUDIT, subject_id=subject,
                payload={
                    "schema_version": "1.0.0", "task": task, "status": reason, "leases": leases,
                    "decisions": [
                        {"operation": operation, "reason": why, "allowed": allowed, "count": count}
                        for (operation, why, allowed), count in sorted(counts.items())
                    ],
                    "executors": {
                        "running": open_runs,
                        **{name: ended.get(name, 0) for name in _OUTCOMES},
                    },
                },
                purpose="governance", actor={"id": "governance:broker", "role": "broker"},
                policy_epoch=epoch, created_at=now, outcome="NO_DECISION", reasons=[reason],
                invalidated_by=["lease_changed", "receipt_added"],
                previous=self.ledger.head(AUDIT, subject),
            )
            self.ledger.append(record)
        return record

    # State

    def _refuse_nested(self) -> None:
        self.store.refuse_nested()
        refuse_nested(self.ledger.db)

    def _require_open(self) -> None:
        if self.store.stopped:
            raise ContractError("stopped")
        if self.ledger.epoch != self.store.epoch:
            raise ContractError("stale_restore")

    def _rows(self, query: str, *values: Any) -> list[sqlite3.Row]:
        cursor = self.store.db.cursor()
        cursor.row_factory = sqlite3.Row
        return cursor.execute(query, values).fetchall()

    def _row(self, lease: str) -> sqlite3.Row:
        rows = self._rows("SELECT * FROM task_leases WHERE lease = ?", lease)
        if not rows:
            raise ContractError("unknown_lease")
        return rows[0]

    def _latest(self, lease: str) -> Record:
        record = self.store.records.head(LEASE, lease)
        if record is None:
            raise ContractError("unknown_lease")
        return record

    def _scope(self, lease: str) -> dict[str, Any]:
        scope: dict[str, Any] = self._latest(lease)["payload"]
        return scope

    def _ended(self, row: sqlite3.Row, now: str) -> str | None:
        """Why this lease gives nothing at this moment, or None if it is in force."""
        if row["state"] not in ("PENDING", "ACTIVE"):
            return "lease_ended"
        if row["epoch"] != self.store.epoch:
            return "stale_policy_epoch"
        if self._basis_revoked(row["lease"]):
            return "revoked"
        if now >= row["expires_at"]:
            return "lease_expired"
        silent = (parse_time(now) - timedelta(seconds=STALL_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        if any(run["seen_at"] < silent for run in self._running(row["lease"])):
            return "executor_stalled"
        reason = self._ended(self._row(row["parent"]), now) if row["parent"] else None
        return reason or ("lease_pending" if row["state"] == "PENDING" else None)

    def _running(self, lease: str) -> list[sqlite3.Row]:
        return self._rows("SELECT * FROM task_running WHERE lease = ? AND settled = 0", lease)

    def _run(self, decision: str) -> sqlite3.Row:
        rows = self._rows("SELECT * FROM task_running WHERE decision = ?", decision)
        if not rows:
            raise ContractError("unknown_decision")
        return rows[0]

    def _settlement(self, decision: str) -> Record:
        record = self.store.records.head(SETTLEMENT, "task:settlement:" + decision.removeprefix("sha256:"))
        if record is None:
            raise ContractError("unknown_record")
        return record

    def _reserved(self, decision: str) -> dict[str, int] | None:
        receipt = self.ledger.get(decision)
        reserved: dict[str, int] | None = receipt["payload"]["reserved"] if receipt else None
        return reserved

    def _basis_revoked(self, lease: str) -> bool:
        basis = self._rows("SELECT item FROM task_basis WHERE lease = ?", lease)
        return any(self.store.is_revoked(item["item"]) for item in basis)

    def _rests_on(self, lease: str, *items: str) -> None:
        """Remember what was relied on. Revoking any of it ends the lease."""
        self.store.db.executemany(
            "INSERT OR IGNORE INTO task_basis VALUES (?, ?)", [(lease, item) for item in items]
        )

    def _used(self, lease: str) -> dict[str, int]:
        found = {row["unit"]: row["used"] for row in self._rows(
            "SELECT * FROM task_usage WHERE lease = ?", lease
        )}
        return {unit: found.get(unit, 0) for unit in UNITS}

    def _short(self, lease: str, wanted: dict[str, int]) -> bool:
        used, budget = self._used(lease), self._scope(lease)["budget"]
        return any(used[unit] + wanted[unit] > budget[unit] for unit in UNITS)

    def _reserve(self, lease: str, amounts: dict[str, int]) -> None:
        self.store.db.executemany(
            "INSERT INTO task_usage VALUES (?1, ?2, ?3)"
            " ON CONFLICT (lease, unit) DO UPDATE SET used = used + ?3",
            [(lease, unit, amounts[unit]) for unit in UNITS],
        )

    def _record(
        self, now: str, operation: str | None, reason: str, allowed: bool, *, lease: str | None,
        paths: list[str] | None = None, subject: str | None = None,
        reserved: dict[str, int] | None = None,
    ) -> Record:
        """Receipts are written after the state they report, so a crash loses permission."""
        with self.ledger.transaction():
            receipt = seal(
                kind=DECISION,
                subject_id=f"task:decision:{self.ledger.count(DECISION) + 1}",
                payload={
                    "schema_version": "1.0.0", "lease": lease, "operation": operation,
                    "allowed": allowed, "reason": reason, "paths": paths, "subject": subject,
                    "reserved": reserved,
                },
                purpose="governance",
                actor={"id": "governance:broker", "role": "broker"},
                policy_epoch=self.ledger.epoch,
                created_at=now,
                outcome="ALLOW" if allowed else "DENY",
                reasons=[reason],
                invalidated_by=["base_changed", "lease_ended", "policy_epoch_advanced"],
            )
            self.ledger.append(receipt)
        return receipt
