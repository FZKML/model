"""Rehearse an import on an in-memory register: resume, readback and rollback.

There is deliberately no provider writer here. A real import needs separate
authorization and must follow the same steps against the real register.
"""

import copy
from collections.abc import Callable
from typing import Any

from fzkml_common import ContractError
from recovery.batches import row_digest

from .snapshot import Register, Values


class Rehearsal:
    """Applies one ready plan. `journal` is plain JSON data and survives a restart."""

    def __init__(
        self,
        profile: dict[str, Any],
        result: dict[str, Any],
        tables: dict[str, list[Values]],
        register: Register,
        journal: list[dict[str, Any]] | None = None,
    ) -> None:
        if result["status"] != "ready":
            raise ContractError("plan_blocked")
        if register.id != result["register"]["id"]:
            raise ContractError("wrong_register")
        self.namespace = profile["namespace"]
        self.tabs = {table["name"]: table["tab"] for table in profile["tables"]}
        self.result, self.tables, self.register = result, tables, register
        self.journal = journal if journal is not None else []

    def _digest(self, tab: str, key: str) -> str | None:
        row = self.register.rows[tab].get(key)
        return None if row is None else row_digest(row)

    def _untouched(self) -> None:
        """The register may differ from the plan only by our own journalled writes."""
        writes = 0
        for step in self.journal:
            now = self._digest(step["tab"], step["key"])
            if now == step["after"]:
                writes += 1
            elif now != step["before"]:
                raise ContractError("concurrent_edit")
        if self.register.version != self.result["register"]["version"] + writes:
            raise ContractError("concurrent_edit")

    def run(
        self, before_write: Callable[[int], None] = lambda _: None
    ) -> dict[tuple[str, str], str]:
        """Apply, or continue after an interruption. Returns the new import ledger entries."""
        self._untouched()
        done = {(step["tab"], step["key"]) for step in self.journal}
        for step in self.journal:  # intent recorded, write lost
            if self._digest(step["tab"], step["key"]) == step["before"]:
                self._write(step)
        for row in self.result["rows"]:
            tab = self.tabs[row["table"]]
            if row["outcome"] not in ("new", "updated") or (tab, row["key"]) in done:
                continue
            before_write(len(self.journal))
            values = self.tables[row["table"]][row["position"]]
            if row_digest(values) != row["digest"]:
                raise ContractError("batch_changed")
            step = {
                "tab": tab,
                "key": row["key"],
                "before": row["previous"],
                "after": row["digest"],
                "restore": copy.deepcopy(self.register.rows[tab].get(row["key"])),
                "values": dict(values),
            }
            # Compare before write: the version covers every other row.
            expected = self.result["register"]["version"] + len(self.journal)
            if self.register.version != expected or self._digest(tab, row["key"]) != step["before"]:
                raise ContractError("concurrent_edit")
            self.journal.append(step)
            before_write(-len(self.journal))
            self._write(step)
        return {
            (row["table"], row["key"]): row["digest"]
            for row in self.result["rows"]
            if row["outcome"] in ("new", "updated", "duplicate")
        }

    def _write(self, step: dict[str, Any]) -> None:
        self.register.rows[step["tab"]][step["key"]] = dict(step["values"])
        self.register.owners[(step["tab"], step["key"])] = self.namespace
        self.register.version += 1
        if self._digest(step["tab"], step["key"]) != step["after"]:
            raise ContractError("readback_mismatch")

    def rollback(self) -> None:
        """Undo our writes in reverse. Stops before touching anything edited since."""
        self._untouched()
        while self.journal:
            step = self.journal[-1]
            if self._digest(step["tab"], step["key"]) == step["after"]:
                if step["restore"] is None:
                    del self.register.rows[step["tab"]][step["key"]]
                    self.register.owners.pop((step["tab"], step["key"]), None)
                else:
                    self.register.rows[step["tab"]][step["key"]] = dict(step["restore"])
                self.register.version -= 1
            self.journal.pop()
