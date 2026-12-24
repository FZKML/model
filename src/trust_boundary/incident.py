"""Ordered incident recovery: stop, isolate, preserve, restore, reauthorize."""

from collections.abc import Iterable
from typing import Any

from fzkml_common import ContractError, Ledger, Record, parse_time, reference, seal

from .authority import Authority
from .store import GovernanceStore

KIND = "incidents.incident"
_ORDER = ("STOPPED", "ISOLATED", "PRESERVED", "RESTORED", "REAUTHORIZED")


class Incidents:
    """Incident records live in the governance store, which is not restored with the ledger.

    Each step is one governance transaction: its effect and its record land together.
    """

    def __init__(self, store: GovernanceStore, authority: Authority) -> None:
        self.store = store
        self.journal = store.records
        self.authority = authority

    def _next(
        self, subject: str, state: str, now: str, reason: str,
        inputs: Iterable[dict[str, str]] = (), **changes: Any,
    ) -> Record:
        previous = self.journal.head(KIND, subject)
        if previous is None:
            raise ContractError("unknown_incident")
        payload = {**previous["payload"], **changes, "state": state}
        if _ORDER.index(state) != _ORDER.index(previous["payload"]["state"]) + 1:
            raise ContractError("invalid_transition")
        return self._write(subject, payload, now, reason, previous, inputs)

    def _write(
        self, subject: str, payload: dict[str, Any], now: str, reason: str, previous: Record | None,
        inputs: Iterable[dict[str, str]] = (),
    ) -> Record:
        record = seal(
            kind=KIND, subject_id=subject, payload=payload, purpose="incident_response",
            actor={"id": "governance:incidents", "role": "incident_recorder"},
            policy_epoch=self.journal.epoch, created_at=now, reasons=[reason], previous=previous,
            inputs=inputs,
        )
        self.journal.append(record)
        return record

    def stop(self, subject: str, category: str, affected: Iterable[str], now: str) -> Record:
        """Close the gate. Anyone may stop; few may resume.

        Stopping a known incident again starts recovery over, with everyone named so far.
        """
        parse_time(now)
        self.store.refuse_nested()
        with self.store.transaction():
            previous = self.journal.head(KIND, subject)
            named = set(affected)
            if previous and previous["payload"]["state"] != "REAUTHORIZED":
                named.update(previous["payload"]["affected"])
            self.store.mark_stopped(subject)
            return self._write(subject, {
                "schema_version": "1.0.0", "category": category, "state": "STOPPED",
                "affected": sorted(named), "evidence": [], "checkpoint": None,
                "policy_epoch_floor": self.store.epoch,
            }, now, "stop_engaged", previous)

    def isolate(self, subject: str, ledger: Ledger, now: str, keys: Iterable[str] = ()) -> Record:
        """Revoke affected principals, keys and key owners, then void every earlier capability."""
        self.store.refuse_nested()
        with self.store.transaction():
            incident = self.journal.head(KIND, subject)
            if incident is None or incident["payload"]["state"] != "STOPPED":
                raise ContractError("invalid_transition")
            keys = list(keys)
            affected = {
                *incident["payload"]["affected"], *(self.authority.key_owner(key).id for key in keys)
            }
            for item in [*affected, *(f"key:{key}" for key in keys)]:
                self.store.mark_revoked(item)
            floor = self.store.raise_epoch(ledger, "incident_isolation")
            record = self._next(
                subject, "ISOLATED", now, "authority_revoked", policy_epoch_floor=floor,
                affected=sorted(affected),
            )
        self.store.synchronize(ledger, "incident_isolation")
        return record

    def preserve(self, subject: str, evidence: Iterable[str], now: str) -> Record:
        digests = sorted(set(evidence))
        if not digests:
            raise ContractError("evidence_missing")
        return self._next(subject, "PRESERVED", now, "evidence_preserved", evidence=digests)

    def restore(
        self, subject: str, ledger: Ledger, *, expected: str, observed: str, now: str
    ) -> Record:
        """Accept restored state only if it is the chosen checkpoint, byte for byte."""
        if expected != observed:
            raise ContractError("checkpoint_mismatch")
        # A restored ledger may be older than governance state. It never lowers the floor.
        self.store.synchronize(ledger, "restore_synchronized")
        return self._next(subject, "RESTORED", now, "checkpoint_verified", checkpoint=observed)

    def reauthorize(self, subject: str, approval: Any, now: str) -> Record:
        """Resume only on a policy owner's approval of this incident's exact last revision."""
        self.store.refuse_nested()
        with self.store.transaction():
            approver = self.authority.verify(
                approval, kind="trust.review", role="policy_owner", now=now
            )
            incident = self.journal.head(KIND, subject)
            if incident is None:
                raise ContractError("unknown_incident")
            link = reference("approval", approval["record"])
            state = incident["payload"]["state"]
            if state == "REAUTHORIZED" and link in incident["envelope"]["inputs"]:
                return incident
            envelope = approval["record"]["envelope"]
            wanted = {"id": subject, "digest": incident["envelope"]["digest"]}
            finding = approval["record"]["payload"]
            if finding["resource"] != wanted or finding["action"] != "resume":
                raise ContractError("review_mismatch")
            if envelope["decision"]["outcome"] != "PASS" or now >= finding["expires_at"]:
                raise ContractError("review_not_passed")
            if envelope["policy_epoch"] != self.store.epoch:
                raise ContractError("stale_policy_epoch")
            # Remembered across restarts. A name nobody ever enrolled has no controller here,
            # and never had authority either.
            involved = self.authority.controllers(incident["payload"]["affected"])
            if approver.plane != "governance" or approver.controller in involved:
                raise ContractError("reviewer_not_independent")
            record = self._next(subject, "REAUTHORIZED", now, "independently_reauthorized", [link])
            self.store.mark_resumed(subject)
            return record
