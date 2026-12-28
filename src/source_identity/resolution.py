"""The only way back for a blocked source: a reviewed decision on one exact conflict."""

from datetime import timedelta
from typing import Any

from fzkml_common import ContractError, Record, parse_time, sha256
from trust_boundary import Authority, GovernanceStore

from .registry import OCCURRENCE, RESOLUTION, Registry

ROLE = "source_reviewer"
MAX_EVIDENCE_AGE = timedelta(days=7)


class Resolutions:
    def __init__(self, store: GovernanceStore, authority: Authority) -> None:
        self.store = store
        self.authority = authority
        self.registry = Registry(store.records, store)

    def record(self, statement: Any, now: str, content: bytes | None = None) -> Record:
        """Admit a resolution, a change of one, or its withdrawal.

        ``content`` is the selected artifact itself. Only a repository has none.
        """
        reviewer = self.authority.verify(statement, kind=RESOLUTION, role=ROLE, now=now)
        if reviewer.plane != "governance":
            raise ContractError("reviewer_outside_governance")
        record: Record = statement["record"]
        finding = record["payload"]
        # A caller's rollback must not be able to undo a withdrawal.
        self.store.refuse_nested()
        with self.store.transaction():
            records = self.store.records
            selected = records.head("source.identity", finding["selected"])
            if selected is None:
                raise ContractError("unknown_identity")
            if record["envelope"]["subject"]["id"] != self.registry.conflict_id(selected["payload"]):
                raise ContractError("resolution_mismatch")
            previous = records.head(RESOLUTION, record["envelope"]["subject"]["id"])
            if finding["status"] == "active":
                self._check(record, selected, reviewer.id, content, now)
            elif previous is None or previous["payload"]["status"] != "active":
                raise ContractError("nothing_to_withdraw")
            records.append(record)
        return record

    def _check(
        self, record: Record, selected: Record, reviewer: str, content: bytes | None, now: str
    ) -> None:
        finding, chosen = record["payload"], selected["envelope"]["subject"]["id"]
        group, conflicts = self.registry.conflict(selected["payload"])
        if not conflicts:
            raise ContractError("nothing_to_resolve")
        reviewed = (set(finding["rejected"]), set(finding["conflicts"]))
        if reviewed != (group - {chosen}, {item["envelope"]["digest"] for item in conflicts}):
            raise ContractError("conflict_changed")
        artifact = selected["payload"]["artifact"]
        held = None if content is None else {"digest": sha256(content), "size": len(content)}
        if held != artifact:
            raise ContractError("artifact_mismatch")
        evidence = self._evidence(record, selected, conflicts, now)
        reporters = {item["envelope"]["actor"]["id"] for item in (evidence, *conflicts)}
        if self.authority.controllers([reviewer]) & self.authority.controllers(reporters):
            raise ContractError("reviewer_not_independent")

    def _evidence(
        self, record: Record, selected: Record, conflicts: list[Record], now: str
    ) -> Record:
        """A new sighting by someone enrolled, after every other report and never used before."""
        records, envelope = self.store.records, record["envelope"]
        digest = record["payload"]["evidence"]
        evidence = records.get(digest)
        if evidence is None or evidence["envelope"]["kind"] != OCCURRENCE:
            raise ContractError("evidence_missing")
        sighting = evidence["payload"]
        if sighting["identity"] != selected["envelope"]["subject"]["id"]:
            raise ContractError("evidence_mismatch")
        # For anything but a repository, this status means that the facts themselves differ.
        if selected["payload"]["type"] != "repository" and sighting["status"] == "conflicting_metadata":
            raise ContractError("evidence_mismatch")
        others = [item for item in conflicts if item["envelope"]["digest"] != digest]
        order = [item["envelope"]["digest"] for item in records.history(OCCURRENCE)]
        if not others or order.index(digest) < max(order.index(i["envelope"]["digest"]) for i in others):
            raise ContractError("evidence_not_fresh")
        seen, moment = parse_time(sighting["observed_at"]), parse_time(now)
        if not moment - MAX_EVIDENCE_AGE <= seen <= parse_time(envelope["created_at"]):
            raise ContractError("evidence_not_fresh")
        history = records.history(RESOLUTION, envelope["subject"]["id"])
        if any(item["payload"]["evidence"] == digest for item in history):
            raise ContractError("evidence_already_used")
        if history and sighting["observed_at"] <= history[-1]["envelope"]["created_at"]:
            raise ContractError("evidence_not_fresh")
        observer = self.authority.principal(evidence["envelope"]["actor"]["id"])
        if self.store.is_revoked(observer.id) or self.store.is_revoked(digest):
            raise ContractError("revoked")
        return evidence
