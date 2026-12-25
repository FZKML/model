"""The reviewer register and the rule that decides whether a change was independently reviewed.

Everything lives in the governance store, so restoring a product ledger cannot bring back a
revoked appointment or lose a dissent. Every statement is authenticated again on each
assessment: a key, person or appointment revoked since then stops counting at once.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal
from trust_boundary import Authority, Principal

from .domains import DOMAINS, REPOSITORIES, PathMap, required_domains

APPOINTMENT = "reviewer.appointment"
CONFLICT = "reviewer.conflict"
REQUEST = "reviewer.request"
DECISION = "reviewer.decision"
RESOLUTION = "reviewer.resolution"
QUALIFICATION = "reviewer.qualification"

_ROLES = {
    APPOINTMENT: "policy_owner",
    CONFLICT: "policy_owner",
    REQUEST: "review_coordinator",
    DECISION: "reviewer",
    RESOLUTION: "policy_owner",
}
_BASIS = {
    "independent": "independent_approval",
    "maintainer": "maintainer_review",
    "assistant": "ai_assistance",
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviewer_auth (
  digest TEXT PRIMARY KEY, key_id TEXT NOT NULL, mac TEXT NOT NULL
) STRICT;
CREATE TRIGGER IF NOT EXISTS reviewer_auth_no_update BEFORE UPDATE ON reviewer_auth
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS reviewer_auth_no_delete BEFORE DELETE ON reviewer_auth
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""


def reviewer_subject(reviewer: str) -> str:
    return f"reviewer:appointment:{reviewer}"


def decision_subject(review: str, reviewer: str) -> str:
    """One line of revisions per reviewer and review, so a changed mind supersedes."""
    return f"{review}:by:{reviewer}"


@dataclass(frozen=True)
class Assessment:
    outcome: str
    reasons: tuple[str, ...]
    payload: dict[str, Any]
    request: Record
    used: tuple[Record, ...]


def _digest(record: Record) -> str:
    return str(record["envelope"]["digest"])


class Register:
    def __init__(self, authority: Authority, maps: PathMap = REPOSITORIES) -> None:
        self.authority = authority
        self.store = authority.store
        self.records = self.store.records
        self.maps = maps
        self.store.db.executescript(_SCHEMA)

    # Recording

    def appoint(self, statement: Any, now: str) -> Record:
        """Record, renew or revoke an appointment. This never checks that a person exists."""
        owner, record, payload = self._open(statement, APPOINTMENT, now)
        if record["envelope"]["subject"]["id"] != reviewer_subject(payload["reviewer"]):
            raise ContractError("subject_mismatch")
        if payload["status"] == "active":
            reviewer = self.authority.principal(payload["reviewer"])
            if not set(payload["domains"]) <= DOMAINS:
                raise ContractError("unknown_domain")
            if parse_time(payload["not_before"]) >= parse_time(payload["expires_at"]):
                raise ContractError("invalid_period")
            # An AI system can help. It cannot be appointed to approve.
            if (payload["nature"] == "ai_system") != (payload["capacity"] == "assistant"):
                raise ContractError("capacity_not_allowed")
            if payload["capacity"] == "independent":
                if owner.controller == reviewer.controller:
                    raise ContractError("self_appointment")
                if {item["domain"] for item in payload["competence"]} != set(payload["domains"]):
                    raise ContractError("competence_not_shown")
        return self._keep(statement)

    def report_conflict(self, statement: Any, now: str) -> Record:
        _, _, payload = self._open(statement, CONFLICT, now)
        if payload["status"] == "active":
            for name in (payload["reviewer"], payload["against"]):
                self.authority.principal(name)
        return self._keep(statement)

    def request(self, statement: Any, now: str) -> Record:
        """Open a review, or reopen it after a force-push or a change of scope."""
        _, _, payload = self._open(statement, REQUEST, now)
        needed = required_domains(payload["repository"], payload["paths"], self.maps)
        if not set(payload["domains"]) <= DOMAINS:
            raise ContractError("unknown_domain")
        if not needed <= set(payload["domains"]):
            raise ContractError("domain_missing")
        for author in payload["authors"]:
            self.authority.principal(author)  # Independence from a stranger cannot be shown.
        return self._keep(statement)

    def decide(self, statement: Any, now: str) -> Record:
        """Record one reviewer's decision. An ineligible decision is refused, not stored."""
        reviewer, record, payload = self._open(statement, DECISION, now)
        review = payload["review"]["id"]
        if record["envelope"]["subject"]["id"] != decision_subject(review, reviewer.id):
            raise ContractError("subject_mismatch")
        request = self._current(review)
        self._eligible(reviewer, record, request, now)
        return self._keep(statement)

    def resolve(self, statement: Any, now: str) -> Record:
        """Close a dissent. The owner must be independent of the authors, and adds no approval."""
        owner, _, payload = self._open(statement, RESOLUTION, now)
        dissent = self.records.get(payload["dissent"])
        if (
            dissent is None or dissent["envelope"]["kind"] != DECISION
            or dissent["envelope"]["decision"]["outcome"] != "FAIL"
        ):
            raise ContractError("unknown_dissent")
        request = self._current(dissent["payload"]["review"]["id"])
        if owner.controller in self.authority.store.controllers(request["payload"]["authors"]):
            raise ContractError("reviewer_not_independent")
        return self._keep(statement)

    # Assessing

    def assess(self, review: str, now: str) -> Assessment:
        """Judge one review from the records alone. Reads only."""
        parse_time(now)
        request = self._current(review)
        body = request["payload"]
        reasons: set[str] = set()
        try:
            self._authentic(request, now)
        except ContractError as error:
            reasons.add(f"request_{error.code}")

        approvals: dict[str, list[Record]] = {domain: [] for domain in body["domains"]}
        dissents: dict[str, list[Record]] = {domain: [] for domain in body["domains"]}
        limits: list[str] = []
        maintainer: set[str] = set()
        assistance = 0
        resolved = self._resolved(now)
        for record in self._decisions(review):
            payload, outcome = record["payload"], record["envelope"]["decision"]["outcome"]
            independent = payload["basis"] == "independent_approval"
            try:
                self._eligible(self._authentic(record, now), record, request, now)
            except ContractError as error:
                reasons.add(error.code)
                # A dissent on this exact change outlives its author's appointment.
                same = (payload["head_commit"], payload["diff_digest"]) == (
                    body["head_commit"], body["diff_digest"]
                )
                if not (independent and outcome == "FAIL" and same):
                    continue
            if payload["basis"] == "maintainer_review":
                maintainer.add(outcome)
            elif payload["basis"] == "ai_assistance":
                assistance += 1
            elif outcome == "NO_DECISION":
                reasons.add("reviewer_abstained")
            elif outcome == "FAIL" and _digest(record) in resolved:
                reasons.add("dissent_resolved")
            else:
                kept = approvals if outcome == "PASS" else dissents
                for domain in set(payload["domains"]) & approvals.keys():
                    kept[domain].append(record)
                if outcome == "PASS":
                    limits.append(self._limit(record))

        domains, statuses = [], set()
        for domain in sorted(approvals):
            passed, failed = approvals[domain], dissents[domain]
            status = (
                "CONTESTED" if passed and failed
                else "REJECTED" if failed else "APPROVED" if passed else "UNCOVERED"
            )
            statuses.add(status)
            domains.append({
                "domain": domain, "status": status,
                "decisions": sorted(_digest(item) for item in passed + failed),
            })
        broken = any(item.startswith("request_") for item in reasons)
        if "UNCOVERED" in statuses:
            reasons.add("domain_uncovered")
        if "CONTESTED" in statuses:
            reasons.add("contested")
        if statuses == {"APPROVED"} and not broken:
            outcome = "PASS"
            reasons.add("independently_reviewed")
        elif "REJECTED" in statuses and not broken:
            outcome = "FAIL"
            reasons.add("independently_rejected")
        else:
            outcome = "NO_DECISION"
        used = {_digest(item): item for kept in (approvals, dissents) for group in kept.values() for item in group}
        payload = {
            "schema_version": "1.0.0",
            "review": {"id": review, "digest": _digest(request)},
            "repository": body["repository"],
            "head_commit": body["head_commit"],
            "diff_digest": body["diff_digest"],
            "domains": domains,
            "maintainer": (
                "FAIL" if "FAIL" in maintainer else "PASS" if "PASS" in maintainer else "NO_DECISION"
            ),
            "ai_assistance": assistance,
            "route": "owner" if statuses & {"CONTESTED", "REJECTED"} else "none",
            "valid_until": min(limits) if outcome == "PASS" else None,
        }
        return Assessment(
            outcome, tuple(sorted(reasons)), payload, request, tuple(used[key] for key in sorted(used))
        )

    def qualify(self, review: str, now: str) -> Record:
        """Assess and keep the result as a further revision, so earlier results stay readable."""
        self.store.refuse_nested()
        with self.store.transaction():
            found = self.assess(review, now)
            subject = f"{review}:qualification"
            record = seal(
                kind=QUALIFICATION, subject_id=subject, payload=found.payload, purpose="review",
                actor={"id": "governance:review_register", "role": "review_register"},
                policy_epoch=self.records.epoch, created_at=now,
                inputs=[
                    reference("request", found.request),
                    *(reference("review", item) for item in found.used),
                ],
                outcome=found.outcome, reasons=found.reasons,
                invalidated_by=[
                    "appointment_revoked", "conflict_reported", "expired", "input_changed",
                    "policy_epoch_advanced", "scope_changed",
                ],
                previous=self.records.head(QUALIFICATION, subject),
            )
            self.records.append(record)
        return record

    def qualified(self, reviewer: str, domain: str, now: str) -> bool:
        """Whether this reviewer holds a current independent appointment for the domain.

        It says nothing about independence from a particular author.
        """
        try:
            appointment = self._appointment(reviewer, now)
        except ContractError:
            return False
        return appointment["capacity"] == "independent" and domain in appointment["domains"]

    def hook(self, clock: Callable[[], str]) -> Callable[[str, str], bool]:
        """For callers such as the memory store (#18) whose check takes no time."""
        return lambda reviewer, domain: self.qualified(reviewer, domain, clock())

    def status(self, now: str) -> Record:
        """The public view: which domains are filled, and nobody's name."""
        reviewers = {
            item["payload"]["reviewer"] for item in self.records.history(APPOINTMENT)
        }
        return seal(
            kind="reviewer.status", subject_id="reviewer:status",
            payload={
                "schema_version": "1.0.0", "as_of": now,
                "roles": [
                    {
                        "domain": domain,
                        "status": "FILLED" if any(
                            self.qualified(name, domain, now) for name in reviewers
                        ) else "UNFILLED",
                    }
                    for domain in sorted(DOMAINS)
                ],
            },
            purpose="governance",
            actor={"id": "governance:review_register", "role": "review_register"},
            policy_epoch=self.records.epoch, created_at=now,
            invalidated_by=["appointment_changed", "expired", "policy_epoch_advanced"],
        )

    # Rules

    def _eligible(self, reviewer: Principal, record: Record, request: Record, now: str) -> None:
        """Raise unless this decision may stand for what it claims to be, right now."""
        envelope, payload, body = record["envelope"], record["payload"], request["payload"]
        appointment = self._appointment(reviewer.id, now)
        if payload["basis"] != _BASIS[appointment["capacity"]]:
            raise ContractError("capacity_mismatch")
        if not set(payload["domains"]) <= set(appointment["domains"]):
            raise ContractError("domain_not_held")
        if payload["review"]["digest"] != _digest(request) or (
            payload["head_commit"], payload["diff_digest"]
        ) != (body["head_commit"], body["diff_digest"]):
            raise ContractError("stale_review")
        if envelope["policy_epoch"] != self.store.epoch:
            raise ContractError("stale_policy_epoch")
        if now >= payload["expires_at"]:
            raise ContractError("review_expired")
        outcome = envelope["decision"]["outcome"]
        if outcome not in ("PASS", "FAIL", "NO_DECISION"):
            raise ContractError("unsupported_outcome")
        if outcome == "NO_DECISION":
            return  # Anyone appointed may abstain, a conflicted reviewer above all.
        if outcome == "PASS" and not set(body["evidence"]) <= set(payload["evidence"]):
            raise ContractError("evidence_not_reviewed")
        if payload["basis"] != "independent_approval":
            return
        if reviewer.controller in self.authority.store.controllers(body["authors"]):
            raise ContractError("self_review")
        if payload["conflicts"]:
            raise ContractError("conflict_declared")
        if self._conflicted(reviewer, body["authors"], now):
            raise ContractError("conflict_undisclosed")

    def _appointment(self, reviewer: str, now: str) -> dict[str, Any]:
        record = self.records.head(APPOINTMENT, reviewer_subject(reviewer))
        if record is None:
            raise ContractError("not_appointed")
        payload: dict[str, Any] = record["payload"]
        if payload["status"] != "active" or self.store.is_revoked(reviewer):
            raise ContractError("appointment_revoked")
        if not payload["not_before"] <= now < payload["expires_at"]:
            raise ContractError("appointment_expired")
        if now >= self.authority.principal(reviewer).expires_at:
            raise ContractError("appointment_expired")
        try:
            self._authentic(record, now)
        except ContractError:
            raise ContractError("appointment_unsupported") from None
        return payload

    def _conflicted(self, reviewer: Principal, authors: list[str], now: str) -> bool:
        parties = self.authority.store.controllers(authors)
        heads = {}
        for item in self.records.history(CONFLICT):
            if item["payload"]["status"] == "withdrawn":
                try:
                    self._authentic(item, now)
                except ContractError:
                    continue  # Someone since revoked cannot have lifted a conflict.
            heads[item["envelope"]["subject"]["id"]] = item["payload"]
        return any(
            item["status"] == "active"
            and reviewer.controller in self.authority.store.controllers([item["reviewer"]])
            and parties & self.authority.store.controllers([item["against"]])
            for item in heads.values()
        )

    def _resolved(self, now: str) -> set[str]:
        found = set()
        for item in self.records.history(RESOLUTION):
            try:
                self._authentic(item, now)
            except ContractError:
                continue
            found.add(item["payload"]["dissent"])
        return found

    def _limit(self, record: Record) -> str:
        """The earliest moment at which a decision that counts now stops counting."""
        reviewer = record["envelope"]["actor"]["id"]
        appointment = self.records.head(APPOINTMENT, reviewer_subject(reviewer))
        limits = [record["payload"]["expires_at"], self.authority.principal(reviewer).expires_at]
        if appointment is not None:
            limits.append(appointment["payload"]["expires_at"])
        return min(limits)

    def _decisions(self, review: str) -> list[Record]:
        """The latest decision of each reviewer on this review."""
        heads: dict[str, Record] = {}
        for record in self.records.history(DECISION):
            if record["payload"]["review"]["id"] == review:
                heads[record["envelope"]["subject"]["id"]] = record
        return [heads[key] for key in sorted(heads)]

    def _current(self, review: str) -> Record:
        request = self.records.head(REQUEST, review)
        if request is None:
            raise ContractError("unknown_review")
        return request

    # Statements

    def _open(self, statement: Any, kind: str, now: str) -> tuple[Principal, Record, dict[str, Any]]:
        speaker = self.authority.verify(statement, kind=kind, role=_ROLES[kind], now=now)
        if speaker.plane != "governance":
            raise ContractError("speaker_outside_governance")
        record: Record = statement["record"]
        return speaker, record, record["payload"]

    def _keep(self, statement: Any) -> Record:
        """Store the record with its authenticator. A caller's rollback must not undo it."""
        self.store.refuse_nested()
        record: Record = statement["record"]
        auth = statement["auth"]
        with self.store.transaction():
            self.records.append(record)
            self.store.db.execute(
                "INSERT OR IGNORE INTO reviewer_auth VALUES (?, ?, ?)",
                (_digest(record), auth["key_id"], auth["mac"]),
            )
        return record

    def _authentic(self, record: Record, now: str) -> Principal:
        row = self.store.db.execute(
            "SELECT key_id, mac FROM reviewer_auth WHERE digest = ?", (_digest(record),)
        ).fetchone()
        if row is None:
            raise ContractError("unauthenticated")
        kind = record["envelope"]["kind"]
        return self.authority.verify(
            {"record": record, "auth": {"key_id": row[0], "mac": row[1]}},
            kind=kind, role=_ROLES[kind], now=now,
        )
