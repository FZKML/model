"""Rehearse exact imports and rollback against an in-memory register."""

import copy
import os
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, canonical, seal, sha256, validate, verify
from recovery import Row, batch_digest, screen
from recovery.batches import row_digest

from .plan import _row, check_profile
from .snapshot import Register, Values, compare_layout

CHECKPOINT = "register.checkpoint"


class Rehearsal:
    """Apply one ready plan to a synthetic register. The checkpoint is private."""

    def __init__(
        self,
        profile: dict[str, Any],
        result: dict[str, Any],
        tables: dict[str, list[Values]],
        register: Register,
        journal: list[dict[str, Any]] | None = None,
    ) -> None:
        if result["status"] != "ready" or result["blockers"]:
            raise ContractError("plan_blocked")
        validate(result, "register/plan-1.0.0.json")
        if register.id != result["register"]["id"] or register.id != profile["register_id"]:
            raise ContractError("wrong_register")
        self.profile = copy.deepcopy(check_profile(profile))
        self.namespace = profile["namespace"]
        self.routes = {table["name"]: table for table in self.profile["tables"]}
        self.result, self.tables, self.register = copy.deepcopy(result), tables, register
        self.actions = [row for row in self.result["rows"] if row["outcome"] in ("new", "updated")]
        keys = {(row["table"], row["key"]) for row in self.actions}
        if len(keys) != len(self.actions) or any(row["table"] not in self.routes for row in self.actions):
            raise ContractError("plan_invalid")
        self.journal = journal if journal is not None else []

    def _values(self, row: dict[str, Any]) -> Values:
        try:
            values = self.tables[row["table"]][row["position"]]
        except (KeyError, IndexError):
            raise ContractError("batch_changed") from None
        if row_digest(values) != row["digest"]:
            raise ContractError("batch_changed")
        return dict(values)

    def _check_staging(self) -> None:
        aliases = {(row["table"], row["legacy"]): row["canonical"] for row in self.profile["aliases"]}
        current = {name: rows for name, rows in self.tables.items() if screen(name) == "research"}
        if len(self.tables) - len(current) != self.result["excluded_tables"]:
            raise ContractError("batch_changed")
        entries = {(row["table"], row["position"]): row for row in self.result["rows"]}
        digests = {}
        for name, rows in current.items():
            checked = []
            for position, values in enumerate(rows):
                pinned = entries.pop((name, position), None)
                fresh = _row(name, self.routes.get(name), aliases, values, position)
                if pinned is None or any(fresh[field] != pinned[field] for field in ("digest", "key", "original_key")):
                    raise ContractError("batch_changed")
                checked.append(Row(fresh["original_key"] or "", fresh["digest"]))
            digests[name] = tuple(checked)
        if entries or batch_digest(self.namespace, digests) != self.result["batch"]:
            raise ContractError("batch_changed")

    def _digest(self, tab: str, key: str) -> str | None:
        row = self.register.rows[tab].get(key)
        return None if row is None else row_digest(row)

    def _baseline_version(self) -> int:
        return int(self.result["register"]["version"])

    def _old_owner(self, step: dict[str, Any]) -> str | None:
        return step.get("owner_before", self.namespace if step["before"] is not None else None)

    def _check_intents(self) -> None:
        if len(self.journal) > len(self.actions):
            raise ContractError("journal_mismatch")
        for step, row in zip(self.journal, self.actions):
            self._check_intent(step, row)

    def _check_intent(self, step: dict[str, Any], row: dict[str, Any]) -> None:
        fields = {"tab", "key", "before", "after", "restore", "values"}
        if set(step) not in (fields, fields | {"owner_before"}):
            raise ContractError("journal_mismatch")
        if (self.routes[row["table"]]["tab"], row["key"], row["previous"], row["digest"]) != (
            step["tab"], step["key"], step["before"], step["after"],
        ):
            raise ContractError("journal_mismatch")
        if (row_digest(step["values"]) != step["after"]
                or (None if step["restore"] is None else row_digest(step["restore"])) != step["before"]
                or self._old_owner(step) not in (None, self.namespace)):
            raise ContractError("journal_mismatch")

    def _untouched(self) -> int:
        """Validate the whole intent prefix before changing any rows."""
        layout = compare_layout(self.profile, self.register)
        if not self.register.complete or not layout["same"]:
            raise ContractError("concurrent_edit")
        self._check_intents()
        writes = 0
        for index, step in enumerate(self.journal):
            key = (step["tab"], step["key"])
            digest, owner = self._digest(*key), self.register.owners.get(key)
            if digest == step["after"] and owner == self.namespace:
                writes += 1
            elif index != len(self.journal) - 1 or (digest, owner) != (step["before"], self._old_owner(step)):
                raise ContractError("concurrent_edit")
        if self.register.version != self._baseline_version() + writes:
            raise ContractError("concurrent_edit")
        return writes

    def run(self, before_write: Callable[[int], None] = lambda _: None) -> dict[tuple[str, str], str]:
        """Apply or resume a validated prefix. Intent is recorded before a write."""
        self._check_staging()
        writes = self._untouched()
        if writes < len(self.journal):
            self._write(self.journal[-1], self._baseline_version() + writes)
        for row in self.actions[len(self.journal):]:
            index = len(self.journal)
            before_write(index)
            tab, key = self.routes[row["table"]]["tab"], row["key"]
            expected = self._baseline_version() + index
            old_owner = self.register.owners.get((tab, key))
            step = {"tab": tab, "key": key, "before": row["previous"], "after": row["digest"],
                    "restore": copy.deepcopy(self.register.rows[tab].get(key)), "values": self._values(row), "owner_before": old_owner}
            if old_owner not in (None, self.namespace):
                raise ContractError("concurrent_edit")
            self._compare(step, expected)
            self.journal.append(step)
            before_write(-len(self.journal))
            self._values(row)
            self._check_intent(step, row)
            self._write(step, expected)
        return {(row["table"], row["key"]): row["digest"] for row in self.result["rows"]
                if row["outcome"] in ("new", "updated", "duplicate")}

    def _compare(self, step: dict[str, Any], expected_version: int) -> None:
        key = (step["tab"], step["key"])
        if self.register.version != expected_version or (self._digest(*key), self.register.owners.get(key)) != (
            step["before"], self._old_owner(step),
        ):
            raise ContractError("concurrent_edit")

    def _write(self, step: dict[str, Any], expected_version: int) -> None:
        self._compare(step, expected_version)
        if row_digest(step["values"]) != step["after"]:
            raise ContractError("journal_mismatch")
        self.register.rows[step["tab"]][step["key"]] = dict(step["values"])
        self.register.owners[(step["tab"], step["key"])] = self.namespace
        self.register.version += 1
        if self._digest(step["tab"], step["key"]) != step["after"]:
            raise ContractError("readback_mismatch")

    def rollback(self) -> None:
        """Undo our writes in reverse, restoring both values and any previous owner."""
        self._untouched()
        while self.journal:
            step = self.journal[-1]
            tab, key = step["tab"], step["key"]
            if self._digest(tab, key) == step["after"]:
                if step["restore"] is None:
                    del self.register.rows[tab][key]
                else:
                    self.register.rows[tab][key] = dict(step["restore"])
                if (owner := self._old_owner(step)) is None:
                    self.register.owners.pop((tab, key), None)
                else:
                    self.register.owners[tab, key] = owner
                self.register.version -= 1
            self.journal.pop()

    def checkpoint(self, *, actor: dict[str, str], at: str, policy_epoch: int) -> Record:
        """Seal intents for durable local storage. This contains private rollback values."""
        if self.profile["synthetic"] is not True:
            raise ContractError("synthetic_profile_required")
        self._check_staging()
        self._untouched()
        body = {"schema_version": "1.0.0", "profile": sha256(canonical(self.profile)), "plan": sha256(canonical(self.result)),
                "intents": [{"tab": step["tab"], "key": step["key"], "before": step["before"], "after": step["after"],
                             "owner_before": self._old_owner(step), "restore": _cells(step["restore"])} for step in self.journal]}
        subject = "register:checkpoint:" + sha256(canonical(body))[7:]
        return seal(kind=CHECKPOINT, subject_id=subject, payload=body, purpose="synthetic_test", actor=actor,
                    policy_epoch=policy_epoch, created_at=at, outcome="NO_DECISION", reasons=["rehearsal_only"],
                    invalidated_by=["policy_epoch_advanced", "plan_changed", "register_changed"])

    def save_checkpoint(self, path: Path, *, actor: dict[str, str], at: str, policy_epoch: int) -> None:
        """Replace a synthetic checkpoint atomically in an existing private directory."""
        data = canonical(self.checkpoint(actor=actor, at=at, policy_epoch=policy_epoch))
        part = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".register-", delete=False) as stream:
                part = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(part, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            raise ContractError("checkpoint_write_failed") from None
        finally:
            if part is not None:
                with suppress(OSError):
                    part.unlink(missing_ok=True)

    def progress(self) -> dict[str, int]:
        """Report validation counts without exposing rows, keys or checkpoint data."""
        self._check_staging()
        applied = self._untouched()
        return {"planned": len(self.actions), "applied": applied, "pending_intents": len(self.journal) - applied,
                "unstarted": len(self.actions) - len(self.journal)}

    @classmethod
    def resume(
        cls, profile: dict[str, Any], result: dict[str, Any], tables: dict[str, list[Values]], register: Register,
        checkpoint: Record, *, policy_epoch: int,
    ) -> "Rehearsal":
        if profile.get("synthetic") is not True:
            raise ContractError("synthetic_profile_required")
        record = verify(checkpoint)
        envelope, body = record["envelope"], record["payload"]
        if envelope["kind"] != CHECKPOINT:
            raise ContractError("wrong_record_kind")
        if envelope["policy_epoch"] != policy_epoch:
            raise ContractError("stale_policy_epoch")
        if envelope["subject"]["id"] != "register:checkpoint:" + sha256(canonical(body))[7:]:
            raise ContractError("checkpoint_mismatch")
        if (body["profile"], body["plan"]) != (sha256(canonical(profile)), sha256(canonical(result))):
            raise ContractError("checkpoint_mismatch")
        run = cls(profile, result, tables, register)
        run._check_staging()
        if len(body["intents"]) > len(run.actions):
            raise ContractError("journal_mismatch")
        for intent, row in zip(body["intents"], run.actions):
            fields = intent["restore"]
            prior = None if fields is None else {one["column"]: one["value"] for one in fields}
            if fields is not None and len(prior) != len(fields):
                raise ContractError("journal_mismatch")
            run.journal.append({**intent, "restore": prior, "values": run._values(row)})
        run._untouched()
        return run


def _cells(values: Values | None) -> list[dict[str, str]] | None:
    return None if values is None else [{"column": column, "value": value} for column, value in sorted(values.items())]
