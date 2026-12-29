"""Opt-in custody for an approved synthetic suggestion between inference and execution."""

import errno
import os
import re
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from broker.scope import covers
from fzkml_common import ContractError, Record, canonical, loads, reference, seal, sha256, verify
from gateway.attempts import Attempts

from .pipeline import edit_digest
from .proposing import Captured, Shown, Work
from .suggesting import SUGGESTION, Carried, Suggesting, Suggestion, task_of

PERMIT = "pipeline.checkpoint_permit"
EVENT = "pipeline.checkpoint"
_LIMIT = 1 << 20
_FILE = re.compile(r"[0-9a-f]{64}\.edit\Z")
_TEMP = re.compile(r"\.pending-[a-z0-9_]+\Z")


class SuggestionCheckpoints:
    """A private directory owned by one governance store. Construct explicitly to enable retention.

    Persist only the approved edit. The lease holder supplies a signed release, which also authenticates
    its identity. Governance can revoke the permit independently of the lease. Call sweep after startup
    and on expiry or revocation; an interrupted file write never authorizes recovery.
    """

    def __init__(self, suggesting: Suggesting, directory: Path, *, byte_limit: int = 16 << 20) -> None:
        if type(byte_limit) is not int or byte_limit < 1:
            raise ContractError("invalid_checkpoint_limit")
        self.suggesting = suggesting
        self.broker, self.records = suggesting.broker, suggesting.records
        self.directory, self.byte_limit = directory, byte_limit
        directory.mkdir(mode=0o700, exist_ok=True)
        mode = directory.lstat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or stat.S_IMODE(mode.st_mode) != 0o700:
            raise ContractError("checkpoint_directory_not_private")
        marker = directory / ".governance"
        with self.records.transaction():
            if marker.exists():
                if self._read(marker, 256) != self.broker.store.instance.encode("ascii"):
                    raise ContractError("checkpoint_directory_not_owned")
            elif any(directory.iterdir()):
                raise ContractError("checkpoint_directory_not_empty")
            else:
                self._put(marker, self.broker.store.instance.encode("ascii"))

    def save(self, suggestion: Suggestion, request: Record, plan: Record, approval: Any, release: Any) -> str:
        """Store an exact approved edit and return an opaque handle. Never starts a task."""
        self.broker.store.refuse_nested()
        now = self._now()
        with self.records.transaction():
            binding = self._authorized(suggestion.record, request, plan, approval, release, now)
            if edit_digest(suggestion.edit) != suggestion.record["payload"]["edit"]:
                raise ContractError("suggestion_mismatch")
            data = canonical({name: value.decode("utf-8") for name, value in suggestion.edit.items()})
            if len(data) > _LIMIT:
                raise ContractError("checkpoint_too_large")
            handle = binding["approval"]
            head = self.records.head(EVENT, _subject(handle))
            blob = self._blob(handle)
            digest = sha256(data)
            if head is not None:
                if head["payload"]["state"] != "ACTIVE":
                    raise ContractError("new_authority_required")
                self._contents(head)
                if head["payload"]["blob"] != digest:
                    raise ContractError("checkpoint_corrupt")
                return handle
            self._make_room(blob, len(data))
            self._put(blob, data)
            self._event(
                handle, "ACTIVE", "checkpoint_saved", now, blob=digest, **binding,
                inputs=[reference("approval", approval["record"]), reference("suggestion", suggestion.record), reference("plan", plan)],
            )
        return handle

    def resume(
        self, handle: str, request: Record, approval: Any, release: Any, issue: int, show: Callable[[Captured], Shown],
    ) -> Carried:
        """Recover at most one approved change. A claim committed before a crash cannot run again."""
        self.broker.store.refuse_nested()
        now = self._now()
        with self.records.transaction():
            event = self._active(handle)
            data = event["payload"]
            original = self.records.get(data["suggestion"])
            plan = self.records.get(data["plan"])
            if original is None or plan is None:
                raise ContractError("new_authority_required")
            binding = self._authorized(original, request, plan, approval, release, now)
            if any(data[key] != value for key, value in binding.items()):
                raise ContractError("checkpoint_mismatch")
            edit = {key: value.encode("utf-8") for key, value in self._contents(event).items()}
            suggestion = Suggestion(original, edit)
            head = self.suggesting._claim(suggestion, plan, data["lease"], now)
        # No worker or callback is invoked before the single-use claim is durable.
        return self.suggesting._run_claimed(head, Work(plan, data["lease"], edit, issue), show, release, now)

    def purge(self, handle: str, release: Any) -> bool:
        """The authenticated holder may discard its checkpoint, even after its lease ends."""
        self.broker.store.refuse_nested()
        now = self._now()
        with self.records.transaction():
            _check_handle(handle)
            head = self.records.head(EVENT, _subject(handle))
            if head is None:
                return False
            data = head["payload"]
            self._holder(release, data["lease"], data["principal"], now)
            if data["state"] == "PURGED":
                return False
            self._purge(head, "purged_by_holder", now)
            return True

    def sweep(self) -> dict[str, int]:
        """Retire expired, withdrawn, consumed or damaged checkpoints and clean interrupted writes."""
        self.broker.store.refuse_nested()
        now = self._now()
        removed, debris = 0, 0
        with self.records.transaction():
            for record in self.records.history(EVENT):
                if record["payload"]["state"] != "ACTIVE":
                    continue
                handle = record["payload"]["approval"]
                if self.records.head(EVENT, _subject(handle)) != record:
                    continue
                reason = self._retire_reason(record, now)
                if reason:
                    self._purge(record, reason, now)
                    removed += 1
            for path in self.directory.iterdir():
                if _FILE.fullmatch(path.name):
                    head = self.records.head(EVENT, "pipeline:checkpoint:" + path.stem)
                    if head is not None and head["payload"]["state"] == "ACTIVE":
                        continue
                elif not _TEMP.fullmatch(path.name):
                    continue
                self._remove(path)
                debris += 1
        return {"purged": removed, "interrupted_files": debris}

    def _authorized(
        self, suggestion: Record, request: Record, plan: Record, approval: Any, release: Any, now: str,
    ) -> dict[str, Any]:
        verify(suggestion)
        verify(request)
        owner = self.broker.authority.verify(approval, kind=PERMIT, role="policy_owner", now=now)
        record = approval["record"]
        envelope, scope = record["envelope"], record["payload"]
        if (owner.plane != "governance" or envelope["purpose"] != "governance"
                or envelope["decision"]["outcome"] != "PASS"):
            raise ContractError("checkpoint_not_approved")
        if envelope["policy_epoch"] != self.records.epoch:
            raise ContractError("stale_policy_epoch")
        suggestion_id = suggestion["envelope"]["digest"]
        if suggestion["envelope"]["kind"] != SUGGESTION or self.records.get(suggestion_id) != suggestion:
            raise ContractError("unknown_suggestion")
        about = suggestion["payload"]
        held = self.records.head("task.lease", scope["lease"])
        if held is None:
            raise ContractError("unknown_lease")
        holder = held["payload"]["agent"]
        self._holder(release, scope["lease"], holder, now)
        if owner.controller == self.broker.authority.principal(holder).controller:
            raise ContractError("checkpoint_not_independent")
        head = self.records.head(SUGGESTION, suggestion["envelope"]["subject"]["id"])
        if head is None or head["envelope"]["digest"] != suggestion_id or about["state"] != "SUGGESTED":
            code = "execution_indeterminate" if head and head["payload"]["state"] == "TAKEN" else "suggestion_used"
            raise ContractError(code)
        lease = self.broker.require_live(scope["lease"], now)
        if not now < scope["expires_at"] <= lease["expires_at"]:
            raise ContractError("checkpoint_expired")
        if self.broker.heads(about["repository"]) != about["base_sha"]:
            raise ContractError("stale_base")
        self.records.require_current(plan)
        if plan["envelope"]["kind"] != "repair.plan":
            raise ContractError("wrong_record_kind")
        paths = {step["path"] for step in plan["payload"]["steps"]}
        if (
            lease["mode"] != "write" or "propose_patch" not in lease["operations"]
            or scope["lease"] == about["asked_under"] or lease["task"] != task_of(suggestion)
            or any(plan["payload"][name] != lease[name] for name in ("task", "repository", "base_sha"))
            or (lease["repository"], lease["base_sha"]) != (about["repository"], about["base_sha"])
            or any(not any(covers(root, path) for root in lease["paths"]) for path in paths)
        ):
            raise ContractError("checkpoint_scope_mismatch")
        receipt, attempt = self._reply(about, request)
        facts = {
            "suggestion": suggestion_id, "request": request["envelope"]["digest"],
            "response": receipt["payload"]["response_digest"], "edit": about["edit"], "plan": plan["envelope"]["digest"],
            "principal": lease["agent"], "task": lease["task"],
            "repository": about["repository"], "base_sha": about["base_sha"],
        }
        if any(scope[key] != value for key, value in facts.items()):
            raise ContractError("checkpoint_mismatch")
        basis = [scope["request"], about["receipt"], receipt["payload"]["profile"], attempt["payload"]["decision"],
                 scope["suggestion"], scope["plan"], about["build_digest"], envelope["digest"]]
        self._live(basis, about["asked_under"])
        return {
            "approval": envelope["digest"], "signer": owner.id, "key": approval["auth"]["key_id"],
            "suggestion": suggestion_id, "plan": scope["plan"], "lease": scope["lease"], "principal": scope["principal"],
            "expires_at": scope["expires_at"], "basis": sorted(set(item for item in basis if item is not None)),
            "origin_lease": about["asked_under"],
        }

    def _reply(self, about: dict[str, Any], request: Record) -> tuple[Record, Record]:
        request_env, wanted = request["envelope"], request["payload"]
        if request_env["kind"] != "inference.request" or request_env["purpose"] != "synthetic_test":
            raise ContractError("checkpoint_source_scope")
        # No right to store derived source content is inferred from permission to perform inference.
        if wanted["data_class"] != "public" or wanted["sources"]:
            raise ContractError("checkpoint_source_scope")
        receipt = self.broker.ledger.get(about["receipt"])
        if receipt is None or receipt["envelope"]["kind"] != "inference.receipt":
            raise ContractError("unknown_receipt")
        said = receipt["payload"]
        if (
            said["state"] != "COMPLETED" or said["request"] != request_env["digest"]
            or said["backend"] != "mock" or said["route"] != "local" or said["response_digest"] is None
        ):
            raise ContractError("checkpoint_source_scope")
        for attempt in Attempts(self.broker.ledger).of(said["request"]):
            progress = attempt["payload"]
            if progress["receipt"] == about["receipt"] and progress["state"] == "SETTLED" and progress["reason"] == "reply_accepted":
                return receipt, attempt
        raise ContractError("unaccounted_reply")

    def _holder(self, release: Any, lease: str, holder: str, now: str) -> None:
        self.suggesting.proposing.pipeline.releases(release, lease)
        actor = self.broker.authority.verify(release, kind="task.order", role="capability_holder", now=now)
        if actor.id != holder:
            raise ContractError("holder_mismatch")

    def _live(self, basis: list[str | None], origin: str) -> None:
        if self.broker.withdrawn(origin) or any(self.broker.store.is_revoked(item) for item in basis if item is not None):
            raise ContractError("revoked")

    def _retire_reason(self, head: Record, now: str) -> str | None:
        data = head["payload"]
        if now >= data["expires_at"]:
            return "checkpoint_expired"
        if head["envelope"]["policy_epoch"] != self.records.epoch:
            return "stale_policy_epoch"
        try:
            self._live(data["basis"], data["origin_lease"])
            self.broker.authority.require_live(data["key"], principal=data["signer"], role="policy_owner", now=now)
            self.broker.require_live(data["lease"], now)
            original = self.records.get(data["suggestion"])
            if original is None:
                return "new_authority_required"
            plan = self.records.get(data["plan"])
            if plan is None:
                return "new_authority_required"
            self.records.require_current(plan)
            actual = self.records.head(SUGGESTION, original["envelope"]["subject"]["id"])
            if actual != original:
                return "execution_indeterminate" if actual and actual["payload"]["state"] == "TAKEN" else "suggestion_used"
            if self.broker.heads(original["payload"]["repository"]) != original["payload"]["base_sha"]:
                return "stale_base"
            self._contents(head)
        except ContractError as error:
            if error.code == "stopped":
                return None  # The stop is reversible and confers no new access.
            if error.code == "checkpoint_unavailable":
                raise
            return error.code
        return None

    def _active(self, handle: str) -> Record:
        _check_handle(handle)
        head = self.records.head(EVENT, _subject(handle))
        if head is None or head["payload"]["state"] != "ACTIVE":
            raise ContractError("new_authority_required")
        return head

    def _contents(self, head: Record) -> dict[str, str]:
        body = head["payload"]
        data = self._read(self._blob(body["approval"]), _LIMIT)
        if sha256(data) != body["blob"]:
            raise ContractError("checkpoint_corrupt")
        try:
            parsed = loads(data)
        except ContractError:
            raise ContractError("checkpoint_corrupt") from None
        if not isinstance(parsed, dict) or not all(isinstance(value, str) for value in parsed.values()):
            raise ContractError("checkpoint_corrupt")
        return parsed

    def _make_room(self, target: Path, incoming: int) -> None:
        used = sum(path.lstat().st_size for path in self.directory.iterdir()
                   if path != target and (_FILE.fullmatch(path.name) or _TEMP.fullmatch(path.name)))
        if used + incoming > self.byte_limit:
            raise ContractError("checkpoint_capacity_exceeded")

    def _blob(self, handle: str) -> Path:
        return self.directory / (handle.removeprefix("sha256:") + ".edit")

    def _put(self, path: Path, data: bytes) -> None:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix=".pending-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            self._sync()
        except OSError:
            raise ContractError("checkpoint_unavailable") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _read(path: Path, limit: int) -> bytes:
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
                mode = os.fstat(handle.fileno())
                if (not stat.S_ISREG(mode.st_mode) or mode.st_uid != os.getuid()
                        or stat.S_IMODE(mode.st_mode) != 0o600 or mode.st_nlink != 1):
                    raise ContractError("checkpoint_corrupt")
                content = handle.read(limit + 1)
        except FileNotFoundError:
            raise ContractError("new_authority_required") from None
        except OSError as error:
            code = "checkpoint_corrupt" if error.errno == errno.ELOOP else "checkpoint_unavailable"
            raise ContractError(code) from None
        if len(content) > limit:
            raise ContractError("checkpoint_corrupt")
        return content

    def _remove(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
            self._sync()
        except OSError:
            raise ContractError("checkpoint_unavailable") from None

    def _sync(self) -> None:
        fd = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _purge(self, head: Record, reason: str, now: str) -> None:
        handle = head["payload"]["approval"]
        self._remove(self._blob(handle))
        self._event(handle, "PURGED", reason, now, previous=head)

    def _event(
        self, handle: str, state: str, reason: str, now: str, *, previous: Record | None = None,
        inputs: list[dict[str, str]] | None = None, **facts: Any,
    ) -> None:
        base = previous["payload"] if previous else {"schema_version": "1.0.0"}
        self.records.append(seal(
            kind=EVENT, subject_id=_subject(handle), purpose="governance",
            actor={"id": "execution:pipeline", "role": "producer"}, policy_epoch=self.records.epoch, created_at=now,
            payload={**base, **facts, "state": state, "reason": reason}, outcome="NO_DECISION", reasons=[reason],
            inputs=inputs or [], previous=previous, invalidated_by=["expired", "authorization_revoked", "base_changed"],
        ))

    def _now(self) -> str:
        return self.suggesting.proposing.pipeline.runner.clock()


def _check_handle(handle: str) -> None:
    if not isinstance(handle, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", handle) is None:
        raise ContractError("unknown_checkpoint")


def _subject(handle: str) -> str:
    return "pipeline:checkpoint:" + handle.removeprefix("sha256:")
