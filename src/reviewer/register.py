"""The reviewer register and the rule that decides whether a change was independently reviewed.

Everything lives in the governance store, so restoring a product ledger cannot bring back a
revoked appointment or lose a dissent. Every statement is authenticated again on each
assessment: a key, person or appointment revoked since then stops counting at once.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal
from trust_boundary import Authority, Principal

from .domains import DOMAINS, REPOSITORIES, PathMap, domains_of, required_domains, within
from .packet import prepare_packet
from .statements import Statements

APPOINTMENT = "reviewer.appointment"
CONFLICT = "reviewer.conflict"
REQUEST = "reviewer.request"
DECISION = "reviewer.decision"
RESOLUTION = "reviewer.resolution"
QUALIFICATION = "reviewer.qualification"
EVIDENCE = "reviewer.evidence"

_ROLES = {
    APPOINTMENT: "policy_owner",
    CONFLICT: "policy_owner",
    REQUEST: "review_coordinator",
    DECISION: "reviewer",
    RESOLUTION: "policy_owner",
    EVIDENCE: "review_coordinator",
}
_BASIS = {
    "independent": "independent_approval",
    "maintainer": "maintainer_review",
    "assistant": "ai_assistance",
}


def reviewer_subject(reviewer: str) -> str:
    return f"reviewer:appointment:{reviewer}"


def decision_subject(review: str, reviewer: str) -> str:
    """One line of revisions per reviewer and review, so a changed mind supersedes."""
    return f"{review}:by:{reviewer}"


def evidence_subject(evidence: str) -> str:
    return f"reviewer:evidence:{evidence.removeprefix('sha256:')}"


def _covers(scopes: Iterable[dict[str, Any]], repository: str, path: str) -> bool:
    return any(
        scope["repository"] == repository
        and (scope["paths"] is None or any(within(path, prefix) for prefix in scope["paths"]))
        for scope in scopes
    )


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
        self.statements = Statements(authority, _ROLES)

    # Recording

    def appoint(self, statement: Any, now: str) -> Record:
        """Record, renew or revoke an appointment. This never checks that a person exists."""
        owner, record, payload = self.statements.open(statement, APPOINTMENT, now)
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
                if self._related(owner.id, [reviewer.id]):
                    raise ContractError("self_appointment")
                if {item["domain"] for item in payload["competence"]} != set(payload["domains"]):
                    raise ContractError("competence_not_shown")
                if "scopes" not in payload:
                    raise ContractError("scope_not_stated")
            for scope in payload.get("scopes", ()):
                if scope["repository"] not in self.maps:
                    raise ContractError("unmapped_repository")
                for path in scope["paths"] or ():
                    if {"", ".", ".."} & set(path.removesuffix("/").split("/")):
                        raise ContractError("unclassified_path")
        return self.statements.keep(statement)

    def report_conflict(self, statement: Any, now: str) -> Record:
        owner, record, payload = self.statements.open(statement, CONFLICT, now)
        line = record["envelope"]["subject"]["id"]
        for item in self.records.history(CONFLICT, line):
            if any(item["payload"][key] != payload[key] for key in ("reviewer", "against")):
                raise ContractError("conflict_people_changed")
        if payload["status"] == "withdrawn" and self._related(owner.id, [payload["reviewer"], payload["against"]]):
            raise ContractError("owner_not_independent")
        if payload["status"] == "active":
            for name in (payload["reviewer"], payload["against"]):
                self.authority.principal(name)
        return self.statements.keep(statement)

    def supersede(self, statement: Any, now: str) -> Record:
        """Say that evidence was replaced or withdrawn. It stops approvals that rest on it for good."""
        _, record, payload = self.statements.open(statement, EVIDENCE, now)
        if record["envelope"]["subject"]["id"] != evidence_subject(payload["evidence"]):
            raise ContractError("subject_mismatch")
        if (payload["status"] == "superseded") != (payload["replaced_by"] is not None) \
                or payload["replaced_by"] == payload["evidence"]:
            raise ContractError("replacement_mismatch")
        return self.statements.keep(statement)

    def request(self, statement: Any, now: str) -> Record:
        """Open a review, or reopen it after a force-push or a change of scope."""
        _, _, payload = self.statements.open(statement, REQUEST, now)
        needed = required_domains(payload["repository"], payload["paths"], self.maps)
        if not set(payload["domains"]) <= DOMAINS:
            raise ContractError("unknown_domain")
        if not needed <= set(payload["domains"]):
            raise ContractError("domain_missing")
        if self._superseded(payload["evidence"]):
            raise ContractError("evidence_superseded")
        for author in payload["authors"]:
            self.authority.principal(author)  # Independence from a stranger cannot be shown.
        return self.statements.keep(statement)

    def decide(self, statement: Any, now: str) -> Record:
        """Record one reviewer's decision. An ineligible decision is refused, not stored."""
        reviewer, record, payload = self.statements.open(statement, DECISION, now)
        review = payload["review"]["id"]
        if record["envelope"]["subject"]["id"] != decision_subject(review, reviewer.id):
            raise ContractError("subject_mismatch")
        request = self._current(review)
        self._eligible(reviewer, record, request, now)
        return self.statements.keep(statement)

    def packet(
        self, review: str, now: str, *, evidence: Iterable[Record] = (),
        tests: Mapping[str, str | None] | None = None, assumptions: Iterable[str] = (),
    ) -> Record:
        """Prepare a packet from the authenticated current request without writing to the register."""
        request = self._current(review)
        self.records.require_current(request)
        self.statements.authentic(request, now)
        if self._superseded(request["payload"]["evidence"]):
            raise ContractError("evidence_superseded")
        if any(self.store.is_revoked(digest) for digest in request["payload"]["evidence"]):
            raise ContractError("revoked")
        return prepare_packet(
            request, evidence=evidence, tests=tests or {}, assumptions=assumptions, maps=self.maps, now=now,
        )

    def resolve(self, statement: Any, now: str) -> Record:
        """Close a dissent. The owner must be independent of the authors, and adds no approval."""
        owner, _, payload = self.statements.open(statement, RESOLUTION, now)
        dissent = self.records.get(payload["dissent"])
        if (
            dissent is None or dissent["envelope"]["kind"] != DECISION
            or dissent["envelope"]["decision"]["outcome"] != "FAIL"
        ):
            raise ContractError("unknown_dissent")
        request = self._current(dissent["payload"]["review"]["id"])
        if self._related(owner.id, request["payload"]["authors"]):
            raise ContractError("reviewer_not_independent")
        return self.statements.keep(statement)

    # Assessing

    def assess(self, review: str, now: str) -> Assessment:
        """Judge one review from the records alone. Reads only."""
        parse_time(now)
        request = self._current(review)
        body = request["payload"]
        reasons: set[str] = set()
        try:
            self.statements.authentic(request, now)
        except ContractError as error:
            reasons.add(f"request_{error.code}")

        wanted = self._wanted(body)
        if wanted.keys() - set(body["domains"]):
            reasons.add("request_domain_missing")
        approvals: dict[str, list[Record]] = {domain: [] for domain in wanted}
        dissents: dict[str, list[Record]] = {domain: [] for domain in wanted}
        limits: list[str] = []
        maintainer: set[str] = set()
        assistance = 0
        superseded = self._superseded(body["evidence"])
        if superseded:
            reasons.add("evidence_superseded")
        parties = self.authority.store.controllers(body["authors"])
        resolved = self._resolved(now)
        for record in self._decisions(review, now):
            payload, outcome = record["payload"], record["envelope"]["decision"]["outcome"]
            independent = payload["basis"] == "independent_approval"
            try:
                self._eligible(self.statements.authentic(record, now), record, request, now)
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
            read = {path for item in passed for path in item["payload"].get("paths", body["paths"])}
            uncovered = sorted(wanted[domain] - read)
            status = (
                "CONTESTED" if passed and failed
                else "REJECTED" if failed else "UNCOVERED" if uncovered or not passed else "APPROVED"
            )
            if passed and uncovered:
                reasons.add("paths_uncovered")
            statuses.add(status)
            domains.append({
                "domain": domain, "status": status,
                "decisions": sorted(_digest(item) for item in passed + failed), "uncovered": uncovered,
            })
        broken = any(item.startswith("request_") for item in reasons)
        if "UNCOVERED" in statuses:
            reasons.add("domain_uncovered")
        if "CONTESTED" in statuses:
            reasons.add("contested")
        if statuses == {"APPROVED"} and not broken and not superseded:
            outcome = "PASS"
            reasons.add("independently_reviewed")
        elif "REJECTED" in statuses and not broken:
            outcome = "FAIL"
            reasons.add("independently_rejected")
        else:
            outcome = "NO_DECISION"
        used = {_digest(item): item for kept in (approvals, dissents) for group in kept.values() for item in group}
        counted = {item["envelope"]["actor"]["id"] for group in approvals.values() for item in group}
        payload = {
            "schema_version": "1.1.0",
            "superseded": superseded,
            # Neither blocks. With one maintainer both are likely, so whoever relies on this has to see it.
            "separation": {
                "appointer_is_author": bool(parties & self._appointers(counted)),
                "coordinator_is_author": bool(
                    parties & self.authority.store.controllers([request["envelope"]["actor"]["id"]])
                ),
            },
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
                    "appointment_revoked", "conflict_reported", "evidence_superseded", "expired", "input_changed",
                    "policy_epoch_advanced", "scope_changed",
                ],
                previous=self.records.head(QUALIFICATION, subject),
            )
            self.records.append(record)
        return record

    def qualified(
        self, reviewer: str, domain: str, now: str, *, repository: str | None = None, paths: Iterable[str] = (),
    ) -> bool:
        """Whether this reviewer holds a current independent appointment for the domain.

        With ``repository`` and ``paths``, the appointment also has to be for each of those paths.
        Without them it may be for something else entirely.

        It says nothing about independence from a particular author: see ``qualified_for``.
        """
        try:
            appointment = self._appointment(reviewer, now)
        except ContractError:
            return False
        if appointment["capacity"] != "independent" or domain not in appointment["domains"]:
            return False
        named = list(paths)
        if repository is None:
            return not named
        return bool(named) and all(_covers(appointment["scopes"], repository, path) for path in named)

    def qualified_for(
        self, reviewer: str, domain: str, authors: Iterable[str], now: str, *,
        repository: str | None = None, paths: Iterable[str] = (),
    ) -> bool:
        """``qualified``, and on another side than every author, with no conflict recorded between them.

        No author, or one nobody ever enrolled, means no: independence cannot be shown.
        """
        names = list(authors)
        known = self.authority.store.controllers
        if not names or not all(known([name]) for name in names) \
                or not self.qualified(reviewer, domain, now, repository=repository, paths=paths):
            return False
        return not known(names) & known([reviewer]) and not self._conflicted(
            self.authority.principal(reviewer), names, now
        )

    def hook(self, clock: Callable[[], str]) -> Callable[[str, str], bool]:
        """For callers such as the memory store (#18) whose check takes no time."""
        return lambda reviewer, domain: self.qualified(reviewer, domain, clock())

    def status(self, now: str) -> Record:
        """The public view: which domains are filled, and nobody's name.

        A domain is filled only if current appointments reach every mapped path of it.
        """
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
                        "status": "FILLED" if self._filled(domain, sorted(reviewers), now) else "UNFILLED",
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

    def _filled(self, domain: str, reviewers: list[str], now: str) -> bool:
        places = [(repository, prefix) for repository, prefixes in self.maps.items()
                  for prefix, domains in prefixes.items() if domain in domains]
        return bool(places) and all(
            any(self.qualified(name, domain, now, repository=repository, paths=[prefix]) for name in reviewers)
            for repository, prefix in places
        )

    def _wanted(self, body: dict[str, Any]) -> dict[str, set[str]]:
        """The paths each domain has to read. A domain added by hand reads everything."""
        wanted: dict[str, set[str]] = {domain: set() for domain in body["domains"]}
        for path in body["paths"]:
            for domain in domains_of(body["repository"], path, self.maps):
                wanted.setdefault(domain, set()).add(path)
        return {domain: paths or set(body["paths"]) for domain, paths in wanted.items()}

    def _superseded(self, evidence: Iterable[str]) -> list[str]:
        """Believed even if its speaker was revoked since: evidence does not get better by that."""
        return sorted(
            item for item in evidence if self.records.head(EVIDENCE, evidence_subject(item)) is not None
        )

    def _appointers(self, reviewers: Iterable[str]) -> frozenset[str]:
        heads = (self.records.head(APPOINTMENT, reviewer_subject(name)) for name in reviewers)
        return frozenset(self.authority.store.controllers(
            [item["envelope"]["actor"]["id"] for item in heads if item is not None]
        ))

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
        read = payload.get("paths", body["paths"])
        if not set(read) <= set(body["paths"]):
            raise ContractError("path_not_requested")
        if not all(_covers(appointment["scopes"], body["repository"], path) for path in read):
            raise ContractError("outside_appointment")
        if self._related(reviewer.id, body["authors"]):
            raise ContractError("self_review")
        if self._related(reviewer.id, [request["envelope"]["actor"]["id"]]):
            # Whoever picks the paths and the evidence must not also judge them.
            raise ContractError("reviewer_is_coordinator")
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
            owner = self.statements.authentic(record, now)
        except ContractError:
            raise ContractError("appointment_unsupported") from None
        if payload["capacity"] == "independent" and "scopes" not in payload:
            raise ContractError("scope_not_stated")
        if payload["capacity"] == "independent" and self._related(owner.id, [reviewer]):
            raise ContractError("appointment_unsupported")
        return payload

    def _related(self, principal: str, others: Iterable[str]) -> bool:
        controllers = self.store.controllers
        return bool(controllers([principal]) & controllers(others))

    def _conflicted(self, reviewer: Principal, authors: list[str], now: str) -> bool:
        parties = self.authority.store.controllers(authors)
        reviewers = self.store.controllers([reviewer.id])
        heads = {}
        for item in self.records.history(CONFLICT):
            if item["payload"]["status"] == "withdrawn":
                try:
                    owner = self.statements.authentic(item, now)
                except ContractError:
                    continue  # Someone since revoked cannot have lifted a conflict.
                body = item["payload"]
                if self._related(owner.id, [body["reviewer"], body["against"]]):
                    continue
            heads[item["envelope"]["subject"]["id"]] = item["payload"]
        return any(
            item["status"] == "active"
            and reviewers & self.store.controllers([item["reviewer"]])
            and parties & self.authority.store.controllers([item["against"]])
            for item in heads.values()
        )

    def _resolved(self, now: str) -> set[str]:
        found = set()
        for item in self.records.history(RESOLUTION):
            try:
                owner = self.statements.authentic(item, now)
            except ContractError:
                continue
            digest = item["payload"]["dissent"]
            dissent = self.records.get(digest)
            if dissent is None or dissent["envelope"]["kind"] != DECISION:
                continue
            request = self.records.head(REQUEST, dissent["payload"]["review"]["id"])
            if request is not None and not self._related(owner.id, request["payload"]["authors"]):
                found.add(digest)
        return found

    def _limit(self, record: Record) -> str:
        """The earliest moment at which a decision that counts now stops counting."""
        reviewer = record["envelope"]["actor"]["id"]
        appointment = self.records.head(APPOINTMENT, reviewer_subject(reviewer))
        limits = [record["payload"]["expires_at"], self.authority.principal(reviewer).expires_at]
        if appointment is not None:
            appointer = self.authority.principal(appointment["envelope"]["actor"]["id"])
            limits += [appointment["payload"]["expires_at"], appointer.expires_at]
        return min(limits)

    def _decisions(self, review: str, now: str) -> list[Record]:
        """The latest decision of each reviewer on this review.

        Only someone appointed could decide, so the appointments name everyone to ask. Reading
        every decision ever made would make each question slower than the last.
        """
        reviewers = sorted({item["payload"]["reviewer"] for item in self.records.history(APPOINTMENT)})
        found = (self._latest(decision_subject(review, name), now) for name in reviewers)
        return [item for item in found if item is not None]

    def _latest(self, subject: str, now: str) -> Record | None:
        """The last revision, except that a revoked one cannot have lifted a dissent."""
        latest: Record | None = None
        for item in self.records.history(DECISION, subject):
            if latest is not None and latest["envelope"]["decision"]["outcome"] == "FAIL":
                try:
                    self.statements.authentic(item, now)
                except ContractError as error:
                    if error.code == "revoked":
                        continue
            latest = item
        return latest

    def _current(self, review: str) -> Record:
        request = self.records.head(REQUEST, review)
        if request is None:
            raise ContractError("unknown_review")
        return request
