"""Transactional acquisition state machine.

Records in the governance store are the only source of state. A file counts for nothing without the matching
record, so a crash can leave a stray file but never an extra permission.
"""

import errno
import hashlib
import math
import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify
from policy import RightsEngine
from trust_boundary import Gate, verify_review

from .transport import Transport, check_url, download

PLAN = "acquisition.plan"
TRANSITION = "acquisition.transition"
ORDER = "acquisition.order"

BEFORE_FETCH = ("DISCOVERED", "SOURCE_REVIEW", "RIGHTS_REVIEW", "SECURITY_REVIEW", "APPROVED")
WITH_BYTES = ("QUARANTINED", "VERIFIED", "INDEXED", "PUBLISHED")
ENDED = ("REJECTED", "EXPIRED", "REVOKED")
_NEXT = dict(zip((*BEFORE_FETCH, *WITH_BYTES[:-1]), (*BEFORE_FETCH[1:], *WITH_BYTES), strict=True))
_BACK = {
    "PUBLISHED": "INDEXED", "INDEXED": "VERIFIED", "VERIFIED": "QUARANTINED",
    "QUARANTINED": "APPROVED",
}
_DAMAGE = ("artifact_mismatch", "bytes_missing")
_MARKER = ".fzkml-intake"
_ORDER_ROLES = ("reviewer", "policy_owner", "rights_reviewer")


class Acquisitions:
    def __init__(
        self, engine: RightsEngine, gate: Gate, directory: Path,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if engine.store is not gate.store or engine.ledger is not gate.ledger:
            raise ContractError("different_store")
        self.engine = engine
        self.gate = gate
        self.ledger = engine.ledger
        self.store = engine.store
        self.records = engine.store.records
        self.authority = engine.authority
        self.monotonic = monotonic
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # recover() deletes unknown files, so never adopt a directory that holds something else
        # or that belongs to another store.
        marker = directory / _MARKER
        owner = marker.read_text() if marker.exists() else ""
        if not owner:
            if any(path != marker for path in directory.iterdir()):
                raise ContractError("directory_not_empty")
            marker.write_text(self.store.instance)
        elif owner != self.store.instance:
            raise ContractError("directory_not_ours")

    # Reading state

    def head(self, acquisition: str) -> Record:
        record = self.records.head(TRANSITION, acquisition)
        if record is None:
            raise ContractError("unknown_acquisition")
        return record

    def state(self, acquisition: str) -> str:
        return str(self.head(acquisition)["payload"]["state"])

    def plan(self, acquisition: str) -> Record:
        record = self.records.get(self.head(acquisition)["payload"]["plan"])
        if record is None:
            raise ContractError("unknown_acquisition")
        return record

    def resource(self, acquisition: str) -> dict[str, str]:
        """What a reviewer or capability must name: this acquisition and its exact plan."""
        return {"id": acquisition, "digest": self.plan(acquisition)["envelope"]["digest"]}

    def _path(self, acquisition: str) -> Path:
        return self.directory / acquisition.rsplit(":", 1)[1]

    # Moving forward

    def discover(self, plan: Record, now: str) -> str:
        """Record a plan. Repeating the same plan returns the same acquisition."""
        verify(plan)
        payload = plan["payload"]
        if plan["envelope"]["kind"] != PLAN:
            raise ContractError("wrong_record_kind")
        if payload["size"] > payload["max_bytes"]:
            raise ContractError("size_exceeded")
        check_url(payload["origin"], payload["allowed_hosts"])
        identity = self.engine.registry.require(payload["identity"])
        artifact = identity["payload"]["artifact"]
        if artifact != {"digest": payload["artifact_digest"], "size": payload["size"]}:
            raise ContractError("artifact_mismatch")
        digest = plan["envelope"]["digest"]
        acquisition = "acquisition:" + hashlib.sha256(digest.encode()).hexdigest()
        with self._locked():
            if self.records.head(TRANSITION, acquisition) is None:
                if now >= payload["expires_at"]:
                    raise ContractError("plan_expired")
                self.records.append(plan)
                self._write(acquisition, None, "DISCOVERED", "plan_recorded", now, digest, [
                    reference("plan", plan), reference("identity", identity),
                ])
        return acquisition

    def submit(self, acquisition: str, now: str) -> Record:
        return self._advance(acquisition, "SOURCE_REVIEW", "submitted", now)

    def accept_source(self, acquisition: str, review: Any, now: str) -> Record:
        return self._reviewed(acquisition, "RIGHTS_REVIEW", "source_review", review, now)

    def accept_rights(self, acquisition: str, decisions: Sequence[Record], now: str) -> Record:
        """Needs separate live decisions for acquisition and for storage."""
        with self._rights(acquisition, ("acquisition", "storage"), decisions, now):
            links = [reference("rights", item) for item in decisions]
            return self._advance(acquisition, "SECURITY_REVIEW", "rights_verified", now, links)

    def approve(self, acquisition: str, review: Any, now: str) -> Record:
        return self._reviewed(acquisition, "APPROVED", "security_review", review, now)

    def fetch(
        self, acquisition: str, transport: Transport, *, request: Any, capability: Any,
        review: Any, decisions: Sequence[Record], now: str,
    ) -> Record:
        """Download once into quarantine. Rights are checked before, during and after."""
        plan = self.plan(acquisition)["payload"]
        needed = ("acquisition", "storage")

        def allowed() -> None:
            if self.store.stopped:
                raise ContractError("stopped")
            if self.state(acquisition) != "APPROVED":
                raise ContractError("invalid_transition")

        allowed()
        with self._rights(acquisition, needed, decisions, now):
            self._require_live(acquisition, now)
            check_url(plan["origin"], plan["allowed_hosts"])
        try:
            if request["record"]["payload"]["resource"] != self.resource(acquisition):
                raise ContractError("resource_mismatch")
            if request["record"]["payload"]["action"] != "acquire":
                raise ContractError("action_mismatch")
            if request["record"]["envelope"]["actor"]["id"] != plan["requester"]:
                raise ContractError("holder_mismatch")
            used = [] if review is None else [reference("review", review["record"])]
            self._refuse_reuse(acquisition, used)
            if review is not None:
                self._apart(acquisition, review)
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        passed = self.gate.check(request, capability, review=review, now=now)
        if not passed.allowed:
            raise ContractError(passed.reason)

        started = self.monotonic()
        start_time = parse_time(now)

        def transfer_time() -> str:
            elapsed = timedelta(seconds=math.ceil(self.monotonic() - started))
            return (start_time + elapsed).strftime("%Y-%m-%dT%H:%M:%SZ")

        def transfer_allowed() -> None:
            allowed()
            current = transfer_time()
            with self._rights(acquisition, needed, decisions, current):
                self._require_live(acquisition, current)

        partial = Path(tempfile.mkdtemp(prefix="partial-", dir=self.directory)) / "bytes"
        try:
            download(
                transport, plan, partial, monotonic=self.monotonic, still_allowed=transfer_allowed
            )
            # Decisions and the plan may have run out while bytes were arriving.
            now = transfer_time()
            with self._rights(acquisition, needed, decisions, now):
                allowed()
                os.chmod(partial, 0o400)
                os.replace(partial, self._path(acquisition))
                links = [reference("gate", passed.receipt), *used]
                links += [reference("rights", item) for item in decisions]
                return self._advance(acquisition, "QUARANTINED", "bytes_received", now, links)
        except ContractError:
            # The file may already be in place. Keep it only if some worker's record vouches for it.
            self._discard(acquisition)
            raise
        finally:
            partial.unlink(missing_ok=True)
            partial.parent.rmdir()

    def verify(self, acquisition: str, decisions: Sequence[Record], now: str) -> Record:
        """Release from quarantine: the bytes on disk still match and may still be kept.

        Bytes that do not match are deleted, and the acquisition goes back to APPROVED.
        """
        self.store.refuse_nested()
        try:
            with self._rights(acquisition, ("storage",), decisions, now):
                if self.state(acquisition) == "QUARANTINED":
                    self._checked_contents(acquisition, collect=False)
                links = [reference("rights", item) for item in decisions]
                return self._advance(acquisition, "VERIFIED", "bytes_verified", now, links)
        except ContractError as error:
            if error.code in _DAMAGE:
                self._reset_if_damaged(acquisition, now)
            raise

    def index(
        self, acquisition: str, index_digest: str, decisions: Sequence[Record], now: str
    ) -> Record:
        """Record an index built elsewhere from the verified bytes."""
        with self._rights(acquisition, ("indexing",), decisions, now):
            if self.state(acquisition) == "VERIFIED":
                self._checked_contents(acquisition, collect=False)
            links = [reference("rights", item) for item in decisions]
            return self._advance(
                acquisition, "INDEXED", "index_recorded", now, links, index_digest=index_digest
            )

    def publish(
        self, acquisition: str, review: Any, decisions: Sequence[Record], now: str
    ) -> Record:
        with self._rights(acquisition, ("retrieval",), decisions, now):
            if self.state(acquisition) == "INDEXED":
                self._checked_contents(acquisition, collect=False)
            return self._reviewed(acquisition, "PUBLISHED", "publish", review, now, decisions)

    @contextmanager
    def opened(
        self, acquisition: str, operation: str, decision: Record, now: str
    ) -> Iterator[bytes]:
        """Hand verified bytes to a reader for one permitted operation. Checked on every read."""
        with self._rights(acquisition, (operation,), [decision], now):
            state = self.state(acquisition)
            if state not in WITH_BYTES[1:]:
                raise ContractError("not_verified")
            if state != "PUBLISHED" and operation not in ("indexing", "embedding"):
                raise ContractError("not_published")
            yield self._checked_contents(acquisition, collect=True)

    def verify_custody(
        self, acquisition: str, decision: Record, *, identity: str, artifact_digest: str, now: str,
    ) -> Record:
        """Return point-in-time evidence for exact verified bytes without releasing them."""
        with self._rights(acquisition, ("storage",), [decision], now):
            plan, head = self.plan(acquisition), self.head(acquisition)
            data = plan["payload"]
            if (data["identity"], data["artifact_digest"]) != (identity, artifact_digest):
                raise ContractError("artifact_mismatch")
            if head["payload"]["state"] not in WITH_BYTES[1:]:
                raise ContractError("not_verified")
            if now < head["envelope"]["created_at"]:
                raise ContractError("time_went_backwards")
            self._require_live(acquisition, now)
            if any(self.store.is_revoked(item["envelope"]["digest"]) for item in (plan, head)):
                raise ContractError("revoked")
            self._checked_contents(acquisition, collect=False)
            return seal(
                kind="acquisition.custody", subject_id=acquisition, purpose="evidence",
                actor={"id": "acquisition:lifecycle", "role": "producer"}, policy_epoch=self.store.epoch,
                created_at=now, inputs=[reference("plan", plan), reference("transition", head), reference("storage", decision)],
                outcome="NO_DECISION", reasons=["verified_bytes_present"],
                invalidated_by=["bytes_changed", "rights_changed", "acquisition_changed", "expired"],
                payload={
                    "schema_version": "1.0.0", "authorizes_use": False, "identity": identity,
                    "artifact_digest": artifact_digest, "size": data["size"], "state": head["payload"]["state"],
                    "requester": data["requester"], "expires_at": min(data["expires_at"], decision["payload"]["expires_at"]),
                },
            )

    # Moving back or ending. These work while the system is stopped.

    def order(self, statement: Any, now: str) -> Record:
        """Apply an authenticated reject, revoke or rollback."""
        try:
            role = statement["record"]["envelope"]["actor"]["role"]
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        if role not in _ORDER_ROLES:
            raise ContractError("role_not_held")
        self.authority.verify(statement, kind=ORDER, role=role, now=now)
        record = statement["record"]
        payload, acquisition = record["payload"], record["payload"]["acquisition"]
        link = reference("order", record)
        # Bytes are deleted below, and a caller's rollback must not bring the state back.
        self.store.refuse_nested()
        with self.store.transaction():
            head = self.head(acquisition)
            if self._is_repeat(head, None, [link]):
                self._discard(acquisition)
                return head
            self._refuse_reuse(acquisition, [link])
            state = head["payload"]["state"]
            if payload["order"] == "reject" and state in BEFORE_FETCH:
                target = "REJECTED"
            elif payload["order"] == "revoke" and state not in ENDED:
                target = "REVOKED"
            elif payload["order"] == "rollback" and state in _BACK:
                target = _BACK[state]
            else:
                raise ContractError("invalid_transition")
            result = self._write(
                acquisition, head, target, payload["reason"], now, head["payload"]["plan"], [link]
            )
        self._discard(acquisition)
        return result

    def expire(self, acquisition: str, now: str) -> Record:
        self.store.refuse_nested()
        with self.store.transaction():
            head = self.head(acquisition)
            state = head["payload"]["state"]
            if state != "EXPIRED":
                if state in ENDED or state == "PUBLISHED":
                    raise ContractError("invalid_transition")
                if now < self.plan(acquisition)["payload"]["expires_at"]:
                    raise ContractError("not_expired")
                head = self._write(
                    acquisition, head, "EXPIRED", "plan_expired", now, head["payload"]["plan"], []
                )
        self._discard(acquisition)
        return head

    def recover(self) -> list[str]:
        """After a restart, delete every file the records do not vouch for.

        Run it before workers start: it also removes downloads in progress.
        """
        removed = []
        known = {}
        for record in self.records.history(TRANSITION):
            acquisition = record["envelope"]["subject"]["id"]
            known[self._path(acquisition).name] = record["payload"]["state"]
        for path in sorted(self.directory.iterdir()):
            stored = path.is_file() and not path.is_symlink()  # The only thing this module writes.
            if path.name == _MARKER or (stored and known.get(path.name) in WITH_BYTES):
                continue
            _remove(path)
            removed.append(path.name)
        return removed

    def reconcile(self, now: str) -> dict[str, str]:
        """After ``recover``, check every stored file and send damaged ones back to APPROVED.

        Returns the reason for each. They need a new review and capability to be fetched again.
        This only takes away, so it also works while the system is stopped.
        """
        parse_time(now)
        self.store.refuse_nested()
        known = {item["envelope"]["subject"]["id"] for item in self.records.history(TRANSITION)}
        reasons = {item: self._reset_if_damaged(item, now) for item in sorted(known)}
        return {item: reason for item, reason in reasons.items() if reason}

    def _reset_if_damaged(self, acquisition: str, now: str) -> str | None:
        with self.store.transaction():
            head = self.head(acquisition)
            if head["payload"]["state"] not in WITH_BYTES:
                return None
            try:
                self._checked_contents(acquisition, collect=False)
                return None
            except ContractError as error:
                if error.code not in _DAMAGE:
                    raise
                reason = error.code
            self._write(acquisition, head, "APPROVED", reason, now, head["payload"]["plan"], [])
        self._discard(acquisition)
        return reason

    # Shared steps

    @contextmanager
    def _locked(self) -> Iterator[None]:
        with self.store.transaction(), self.ledger.transaction():
            if self.store.stopped:
                raise ContractError("stopped")
            if self.ledger.epoch != self.store.epoch:
                raise ContractError("stale_restore")
            yield

    @contextmanager
    def _rights(
        self, acquisition: str, operations: tuple[str, ...], decisions: Sequence[Record], now: str
    ) -> Iterator[None]:
        """Hold one live decision per operation, for this object and this requester."""
        plan = self.plan(acquisition)["payload"]
        if len(decisions) != len(operations):
            raise ContractError("rights_missing")
        if not operations:
            yield
            return
        with self.engine.using(
            decisions[0], principal=plan["requester"], operation=operations[0],
            identity=plan["identity"], now=now,
        ), self._rights(acquisition, operations[1:], decisions[1:], now):
            yield

    def _reviewed(
        self, acquisition: str, target: str, action: str, review: Any, now: str,
        decisions: Sequence[Record] = (),
    ) -> Record:
        requester = self.authority.principal(self.plan(acquisition)["payload"]["requester"])
        with self._locked():
            verify_review(
                self.authority, review, action=action, resource=self.resource(acquisition),
                apart_from=(requester,), now=now,
            )
            self._apart(acquisition, review)
            links = [reference("review", review["record"])]
            links += [reference("rights", item) for item in decisions]
            return self._advance(acquisition, target, f"{action}_passed", now, links)

    def _apart(self, acquisition: str, review: Any) -> None:
        """Refuse a reviewer who ever shared a controller with the requester, not only one who does now."""
        requester = self.plan(acquisition)["payload"]["requester"]
        reviewer = review["record"]["envelope"]["actor"]["id"]
        known = self.authority.controllers
        if known([reviewer]) & known([requester]):
            raise ContractError("reviewer_not_independent")

    def _require_live(self, acquisition: str, now: str) -> None:
        if now >= self.plan(acquisition)["payload"]["expires_at"]:
            raise ContractError("plan_expired")

    @staticmethod
    def _is_repeat(head: Record, target: str | None, links: list[dict[str, str]]) -> bool:
        return (target is None or head["payload"]["state"] == target) and all(
            link in head["envelope"]["inputs"] for link in links
        )

    def _refuse_reuse(self, acquisition: str, links: list[dict[str, str]]) -> None:
        """A review or order counts once, so a rollback needs fresh evidence to undo."""
        used = {
            item["digest"]
            for record in self.records.history(TRANSITION, acquisition)
            for item in record["envelope"]["inputs"]
        }
        if any(link["role"] in ("review", "order") and link["digest"] in used for link in links):
            raise ContractError("evidence_already_used")

    def _advance(
        self, acquisition: str, target: str, reason: str, now: str,
        links: Sequence[dict[str, str]] = (), index_digest: str | None = None,
    ) -> Record:
        """Move exactly one step forward, or return the step if it already happened."""
        with self._locked():
            head = self.head(acquisition)
            if self._is_repeat(head, target, list(links)) and (
                index_digest in (None, head["payload"]["index_digest"])
            ):
                return head
            if _NEXT.get(head["payload"]["state"]) != target:
                raise ContractError("invalid_transition")
            self._require_live(acquisition, now)
            self._refuse_reuse(acquisition, list(links))
            # A conflict reported since the last step stops the next one.
            self.engine.registry.require(self.plan(acquisition)["payload"]["identity"])
            return self._write(
                acquisition, head, target, reason, now, head["payload"]["plan"], list(links),
                index_digest,
            )

    def _write(
        self, acquisition: str, head: Record | None, state: str, reason: str, now: str,
        plan: str, links: list[dict[str, str]], index_digest: str | None = None,
    ) -> Record:
        parse_time(now)
        if head and now < head["envelope"]["created_at"]:
            raise ContractError("time_went_backwards")
        if index_digest is None and head and state in ("INDEXED", "PUBLISHED"):
            index_digest = head["payload"]["index_digest"]
        record = seal(
            kind=TRANSITION, subject_id=acquisition,
            payload={
                "schema_version": "1.0.0", "plan": plan, "state": state, "reason": reason,
                "from": head["payload"]["state"] if head else None, "index_digest": index_digest,
            },
            purpose="acquisition", actor={"id": "acquisition:lifecycle", "role": "state_machine"},
            policy_epoch=self.store.epoch, created_at=now, inputs=links, reasons=[reason],
            invalidated_by=["input_changed", "rights_changed", "source_conflict_reported"],
            previous=head,
        )
        self.records.append(record)
        return record

    def _checked_contents(self, acquisition: str, *, collect: bool) -> bytes:
        plan = self.plan(acquisition)["payload"]
        remaining = plan["size"]
        digest = hashlib.sha256()
        content = bytearray() if collect else None
        path = self._path(acquisition)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stored:
                initial = os.fstat(stored.fileno())
                if not stat.S_ISREG(initial.st_mode) or initial.st_nlink != 1:
                    raise ContractError("bytes_missing")
                if initial.st_size != remaining:
                    raise ContractError("artifact_mismatch")
                while remaining:
                    chunk = stored.read(min(remaining, 1 << 20))
                    if not chunk:
                        raise ContractError("artifact_mismatch")
                    digest.update(chunk)
                    remaining -= len(chunk)
                    if content is not None:
                        content.extend(chunk)
                if stored.read(1) or "sha256:" + digest.hexdigest() != plan["artifact_digest"]:
                    raise ContractError("artifact_mismatch")
                current = os.stat(path, follow_symlinks=False)
                if _file_stamp(current) != _file_stamp(initial):
                    raise ContractError("artifact_mismatch")
        except OSError as error:
            code = "bytes_missing" if error.errno in (errno.ENOENT, errno.ELOOP, errno.EISDIR) else "bytes_unavailable"
            raise ContractError(code) from None
        return bytes(content) if content is not None else b""

    def _discard(self, acquisition: str) -> None:
        """Remove bytes once the records say there should be none."""
        with self.store.transaction():
            if self.state(acquisition) not in WITH_BYTES:
                _remove(self._path(acquisition))


def _file_stamp(record: os.stat_result) -> tuple[int, ...]:
    return (record.st_dev, record.st_ino, record.st_mode, record.st_nlink, record.st_size,
            record.st_mtime_ns, record.st_ctime_ns)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
