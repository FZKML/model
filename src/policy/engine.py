"""Default-deny rights engine. No operation implies another and no path falls back to allow."""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from copy import copy, deepcopy
from dataclasses import dataclass
from datetime import timedelta
from itertools import islice
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, parse_time, reference, seal, verify
from fzkml_common.envelope import DEFAULT_READER
from source_identity import Registry
from trust_boundary import Authority, GovernanceStore

from .snapshot import Snapshot, VerifiedReader

GRANT = "rights.grant"
REQUEST = "rights.request"
DECISION = "rights.decision"
MAX_TTL_SECONDS = 900
MAX_BATCH = 512  # About a second under the lock. Another writer gives up after ten.

# Strongest first. When several apply, the first is reported.
REASONS = (
    "rights_withdrawn",
    "rights_conflicting",
    "rights_prohibited",
    "rights_unknown",
    "rights_not_verified",
    "rights_expired",
    "rights_not_yet_valid",
    "principal_not_covered",
    "purpose_not_covered",
    "audience_not_covered",
    "condition_not_accepted",
)
_AUDIENCES = ("named_principals", "organization", "public")


@dataclass(frozen=True)
class _Permission:
    grants: tuple[Record, ...]
    conditions: frozenset[str]
    expires_at: str


def _strongest(reasons: set[str]) -> str:
    return min(reasons, key=REASONS.index)


class RightsEngine:
    def __init__(self, store: GovernanceStore, ledger: Ledger, authority: Authority) -> None:
        """Grants and sources live in the governance store, so restoring ``ledger`` keeps them."""
        self.store = store
        self.ledger = ledger
        self.authority = authority
        self.registry = Registry(store.records, store)
        self._reader = VerifiedReader(store.records.reader)
        self._decision_reader = VerifiedReader(ledger.reader)

    # Grants

    def record_grant(self, statement: Any, now: str) -> Record:
        """Admit a grant, change or withdrawal authenticated by a governance rights reviewer."""
        # A caller's rollback must not be able to undo a withdrawal.
        self.store.refuse_nested()
        records = self.store.records
        with self.store.transaction():
            reviewer = self.authority.verify(statement, kind=GRANT, role="rights_reviewer", now=now)
            if reviewer.plane != "governance":
                raise ContractError("reviewer_outside_governance")
            record: Record = statement["record"]
            grant = record["payload"]
            if grant["effect"] == "permit" and grant["status"] == "active":
                if record["envelope"]["policy_epoch"] != self.store.epoch:
                    raise ContractError("stale_policy_epoch")
                # An unenrolled grantee has no known controller, so independence cannot be shown.
                for grantee in grant["principals"]:
                    self.authority.principal(grantee)
                if self._related(reviewer.id, grant["principals"]):
                    raise ContractError("reviewer_not_independent")
            if grant["verification"] == "VERIFIED" and grant["proof_digest"] is None:
                raise ContractError("proof_missing")
            if parse_time(grant["not_before"]) >= parse_time(grant["expires_at"]):
                raise ContractError("invalid_period")
            identity = records.head("source.identity", grant["identity"])
            if identity is None:
                raise ContractError("unknown_identity")
            artifact = identity["payload"]["artifact"]
            if grant["revision"] != identity["payload"]["revision"] or grant["artifact_digest"] != (
                artifact["digest"] if artifact else None
            ):
                raise ContractError("artifact_mismatch")
            if artifact is None and grant["effect"] == "permit":
                raise ContractError("permit_needs_exact_bytes")
            previous = records.head(GRANT, record["envelope"]["subject"]["id"])
            if previous and any(
                previous["payload"][field] != grant[field] for field in ("identity", "effect")
            ):
                raise ContractError("grant_rebound")
            records.append(record)
        return record

    # Decisions

    def decide(self, statement: Any, now: str, ttl_seconds: int = MAX_TTL_SECONDS) -> Record:
        """Decide one authenticated request and record the outcome, allowed or denied."""
        if not 0 < ttl_seconds <= MAX_TTL_SECONDS:
            raise ContractError("lifetime_exceeded")
        with self._locked():
            principal = self.authority.verify(
                statement, kind=REQUEST, role="rights_requester", now=now
            )
            record = statement["record"]
            request = record["payload"]
            self._require_open(record["envelope"]["policy_epoch"])
            permission: _Permission | None = None
            try:
                permission = self._evaluate(self._snapshot(), principal.id, request, now)
                reason = "rights_verified"
            except ContractError as error:
                if error.code not in REASONS:
                    raise
                reason = error.code
            limit = parse_time(now) + timedelta(seconds=ttl_seconds)
            expires = limit.strftime("%Y-%m-%dT%H:%M:%SZ")
            grants = permission.grants if permission else ()
            decision = seal(
                kind=DECISION,
                subject_id=f"rights:decision:{self.ledger.count(DECISION) + 1}",
                payload={
                    **request,
                    "principal": principal.id,
                    "key_id": statement["auth"]["key_id"],
                    "allowed": permission is not None,
                    "reason": reason,
                    "conditions": sorted(permission.conditions) if permission else [],
                    "grants": sorted(grant["envelope"]["digest"] for grant in grants),
                    "expires_at": min(expires, permission.expires_at) if permission else now,
                },
                purpose=request["operation"],
                actor={"id": "governance:rights_engine", "role": "rights_engine"},
                policy_epoch=self.ledger.epoch,
                created_at=now,
                inputs=[reference("request", record), *(reference("grant", item) for item in grants)],
                outcome="ALLOW" if permission else "DENY",
                reasons=[reason],
                invalidated_by=[
                    "expired", "grant_changed", "policy_epoch_advanced", "source_conflict_reported",
                ],
            )
            self.ledger.append(decision)
        return decision

    @contextmanager
    def using(
        self, decision: Record, *, principal: str, operation: str, identity: str, now: str,
        declared_purpose: str | None = None, audience: str | None = None,
    ) -> Iterator[Record]:
        """Hold rights steady while the body runs, or refuse.

        A cached decision is only a hint: everything is evaluated again. A withdrawal waits
        for the body to finish, or is seen before it starts. Keep the body short.
        """
        parse_time(now)
        with self._locked():
            stored = self._stored(decision)
            if stored is None:
                raise ContractError("unknown_decision")
            self._require_usable(self._snapshot(), stored, principal, operation, identity, now, declared_purpose, audience)
            yield deepcopy(stored)

    def refusals(
        self, uses: Iterable[tuple[Record, str]], *, principal: str, operation: str, now: str,
        declared_purpose: str | None = None, audience: str | None = None,
    ) -> list[str | None]:
        """For each decision and identity: None if ``using`` would accept it now, else its code.

        All are answered for one moment, under one lock, and what several share is read once.
        At most MAX_BATCH pairs, and as many sources in all their decisions together.
        The answers are already old when this returns. To act on one, call ``using``.
        """
        parse_time(now)
        asked = list(islice(uses, MAX_BATCH + 1))
        if len(asked) > MAX_BATCH:
            raise ContractError("batch_too_large")
        given = {id(decision): decision for decision, _ in asked}
        answers: list[str | None] = []
        with self._locked():
            known = {key: self._stored(decision) for key, decision in given.items()}
            sources = {
                item["envelope"]["digest"]: len(item["payload"]["sources"]) for item in known.values() if item
            }
            if sum(sources.values()) > MAX_BATCH:
                raise ContractError("batch_too_large")
            snapshot = self._snapshot()
            for decision, identity in asked:
                stored = known.get(id(decision))
                try:
                    if stored is None:
                        raise ContractError("unknown_decision")
                    self._require_usable(snapshot, stored, principal, operation, identity, now, declared_purpose, audience)
                    answers.append(None)
                except ContractError as error:
                    answers.append(error.code)
        return answers

    def _stored(self, decision: Record) -> Record | None:
        """Use only the current ledger's verified bytes, with exact equality to the caller's input."""
        try:
            digest = decision["envelope"]["digest"]
            if not isinstance(digest, str):
                return None
            given = canonical(decision)
            if self.ledger.reader is not DEFAULT_READER:
                verify(decision)
        except (ContractError, KeyError, TypeError):
            return None
        ledger = copy(self.ledger)
        if ledger.reader is self._decision_reader.inner:
            ledger.reader = self._decision_reader
        stored = ledger.get(digest)
        if stored is None or stored["envelope"]["kind"] != DECISION or canonical(stored) != given:
            return None
        return stored

    def _require_usable(
        self, snapshot: Snapshot, stored: Record, principal: str, operation: str, identity: str, now: str,
        declared_purpose: str | None, audience: str | None,
    ) -> None:
        payload = stored["payload"]
        if not payload["allowed"]:
            raise ContractError("decision_denied")
        if payload["principal"] != principal:
            raise ContractError("principal_mismatch")
        if payload["operation"] != operation:
            raise ContractError("operation_mismatch")
        if declared_purpose is not None and payload["declared_purpose"] != declared_purpose:
            raise ContractError("purpose_mismatch")
        if audience is not None and (audience not in _AUDIENCES or _AUDIENCES.index(audience) > _AUDIENCES.index(payload["audience"])):
            raise ContractError("audience_not_covered")
        if identity not in {source["identity"] for source in payload["sources"]}:
            raise ContractError("source_mismatch")
        if not stored["envelope"]["created_at"] <= now < payload["expires_at"]:
            raise ContractError("decision_expired")
        self._require_open(stored["envelope"]["policy_epoch"])
        self.authority.require_live(
            payload["key_id"], principal=principal, role="rights_requester", now=now
        )
        pinned = [stored["envelope"]["digest"]] + [
            item["digest"] for item in stored["envelope"]["inputs"] if item["role"] == "request"
        ]
        if any(self.store.is_revoked(digest) for digest in pinned):
            raise ContractError("revoked")
        digest = stored["envelope"]["digest"]
        if digest not in snapshot.current:
            try:
                current = self._evaluate(snapshot, principal, payload, now)
                snapshot.current[digest] = sorted(item["envelope"]["digest"] for item in current.grants)
            except ContractError as error:
                snapshot.current[digest] = error
        grants = snapshot.current[digest]
        if isinstance(grants, ContractError):
            raise ContractError(grants.code)
        if grants != payload["grants"]:
            raise ContractError("stale_authorization")

    def _snapshot(self) -> Snapshot:
        """Call with the lock held, and let go of it before the lock."""
        return Snapshot(self.store, self._reader)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        # Always governance store first, then ledger, so two callers cannot deadlock.
        with self.store.transaction(), self.ledger.transaction():
            yield

    def _require_open(self, epoch: int) -> None:
        if self.store.stopped:
            raise ContractError("stopped")
        if self.ledger.epoch != self.store.epoch:
            raise ContractError("stale_restore")
        if epoch != self.store.epoch:
            raise ContractError("stale_policy_epoch")

    # Evaluation

    def _evaluate(
        self, snapshot: Snapshot, principal: str, request: dict[str, Any], now: str
    ) -> _Permission:
        """Intersect every source and every container above it."""
        reasons: set[str] = set()
        found: list[_Permission] = []
        for source in request["sources"]:
            try:
                found.extend(self._source(snapshot, source, principal, request, now))
            except ContractError as error:
                if error.code not in REASONS:
                    raise  # A damaged record is no answer about rights.
                reasons.add(error.code)
        if reasons:
            raise ContractError(_strongest(reasons))
        conditions = frozenset().union(*(item.conditions for item in found))
        if "local_processing_only" in conditions and (
            request["operation"] in ("external_inference", "redistribution")
            or request["audience"] == "public"
        ):
            raise ContractError("rights_prohibited")
        if not conditions <= set(request["accepted_conditions"]):
            raise ContractError("condition_not_accepted")
        grants = {grant["envelope"]["digest"]: grant for item in found for grant in item.grants}
        return _Permission(
            tuple(grants[key] for key in sorted(grants)),
            conditions,
            min(item.expires_at for item in found),
        )

    def _source(
        self, snapshot: Snapshot, source: dict[str, Any], principal: str, request: dict[str, Any], now: str
    ) -> list[_Permission]:
        if self._source_withdrawn(snapshot, source["identity"]):
            raise ContractError("rights_withdrawn")
        payload = self._known(snapshot, source["identity"])
        if payload["artifact"] is None or (source["revision"], source["artifact_digest"]) != (
            payload["revision"], payload["artifact"]["digest"]
        ):
            raise ContractError("rights_unknown")
        permissions = [self._object(snapshot, source["identity"], principal, request, now)]
        # Restrictions flow down from parents. Permission never does.
        parent = payload["locator"].get("container")
        while parent:
            permissions.append(self._object(snapshot, parent, principal, request, now))
            payload = self._known(snapshot, parent)
            parent = payload["locator"].get("container")
        repository = payload["locator"].get("repository")
        if repository:
            self._restrictions(self._grants(snapshot, repository, principal, request)[1])
        return permissions

    def source_withdrawn(self, identity: str) -> bool:
        """Whether an exact source or an ancestor has a durable governance tombstone."""
        with self.store.transaction():
            return self._source_withdrawn(self._snapshot(), identity)

    def _source_withdrawn(self, snapshot: Snapshot, identity: str) -> bool:
        walked: set[str] = set()
        current: str | None = identity
        while current is not None and current not in snapshot.withdrawals:
            if current in walked:
                raise ContractError("rights_conflicting")
            walked.add(current)
            if self.store.is_revoked(current):
                break
            record = snapshot.records.head("source.identity", current)
            if record and self.store.is_revoked(record["envelope"]["digest"]):
                break
            locator = record["payload"]["locator"] if record else {}
            current = locator.get("container") or locator.get("repository")
        withdrawn = current is not None and (current in walked or snapshot.withdrawals[current])
        snapshot.withdrawals.update(dict.fromkeys(walked, withdrawn))
        return withdrawn

    @staticmethod
    def _known(snapshot: Snapshot, identity: str) -> dict[str, Any]:
        """Payload of an unconflicted source. Unknown looks the same as having no rights."""
        try:
            payload: dict[str, Any] = snapshot.registry.require(identity)["payload"]
        except ContractError as error:
            conflict = error.code == "source_conflict"
            raise ContractError("rights_conflicting" if conflict else "rights_unknown") from None
        return payload

    def _grants(
        self, snapshot: Snapshot, identity: str, principal: str, request: dict[str, Any]
    ) -> tuple[list[Record], list[Record]]:
        """Latest revision of every grant naming this object and operation, then all that restrict.

        A grant that once covered the operation still counts, so narrowing a grant or
        withdrawing it cannot make it disappear from view.
        """
        operation = request["operation"]
        # Everything about the request that the result depends on.
        key = (identity, principal, operation, request["declared_purpose"], request["audience"])
        if key in snapshot.grants:
            return snapshot.grants[key]
        latest: dict[str, Record] = {}
        restricting: dict[str, list[Record]] = {}
        covering: set[str] = set()
        reached: set[str] = set()
        for record in snapshot.records.find(GRANT, "identity", identity):
            subject, payload = record["envelope"]["subject"]["id"], record["payload"]
            latest[subject] = record
            covers = self._covers(payload, principal, request)
            # A revision settles only what it names, and only while its reviewer is trusted.
            # Otherwise it adds its own restrictions and leaves the earlier ones standing.
            settles = operation in payload["operations"] and not self._disowned(record)
            if payload["effect"] == "permit" and payload["status"] == "active":
                settles = settles and (covers or subject not in reached)
            standing = [] if settles else restricting.get(subject, [])
            # An active prohibition says nothing about an operation that it does not name.
            named = operation in payload["operations"] or (payload["effect"], payload["status"]) != (
                "prohibit", "active"
            )
            restricting[subject] = [*standing, record] if named else standing
            if operation in payload["operations"]:
                covering.add(subject)
            if covers:
                reached.add(subject)
        subjects = sorted(covering)
        snapshot.grants[key] = (
            [latest[subject] for subject in subjects],
            [record for subject in subjects for record in restricting[subject]],
        )
        return snapshot.grants[key]

    @staticmethod
    def _covers(payload: dict[str, Any], principal: str, request: dict[str, Any]) -> bool:
        """Whether this revision speaks about this exact request, whatever it says."""
        return (
            request["operation"] in payload["operations"]
            and principal in payload["principals"]
            and request["declared_purpose"] in payload["purposes"]
            and _AUDIENCES.index(request["audience"]) <= _AUDIENCES.index(payload["audience"])
        )

    def _related(self, reviewer: str, grantees: list[str]) -> bool:
        """Did reviewer and any grantee ever share a controller?"""
        controllers = self.authority.controllers
        return bool(controllers([reviewer]) & controllers(grantees))

    def _disowned(self, grant: Record) -> bool:
        envelope = grant["envelope"]
        return self.store.is_revoked(envelope["actor"]["id"]) or self.store.is_revoked(envelope["digest"])

    @staticmethod
    def _restrictions(grants: list[Record]) -> None:
        payloads = [grant["payload"] for grant in grants]
        if any(p["effect"] == "permit" and p["status"] == "withdrawn" for p in payloads):
            raise ContractError("rights_withdrawn")
        active = {p["effect"] for p in payloads if p["status"] == "active"}
        if any(p["status"] == "disputed" for p in payloads) or active == {"permit", "prohibit"}:
            raise ContractError("rights_conflicting")
        # A prohibition holds until withdrawn, whatever its dates, principals or purposes.
        if "prohibit" in active:
            raise ContractError("rights_prohibited")

    def _object(
        self, snapshot: Snapshot, identity: str, principal: str, request: dict[str, Any], now: str
    ) -> _Permission:
        grants, restricting = self._grants(snapshot, identity, principal, request)
        self._restrictions(restricting)
        usable: list[Record] = []
        reasons: set[str] = set()
        for grant in grants:
            if grant["payload"]["effect"] == "permit":
                reason = self._unusable(grant, principal, request, now)
                # Unblocking a source brings no permission back: a reviewer must grant it again.
                if not snapshot.registry.follows_resolution(identity, grant):
                    reason = reason or "rights_not_verified"
                if reason:
                    reasons.add(reason)
                else:
                    usable.append(grant)
        if not usable:
            raise ContractError(_strongest(reasons or {"rights_unknown"}))
        return _Permission(
            tuple(usable),
            frozenset(code for grant in usable for code in grant["payload"]["conditions"]),
            min(grant["payload"]["expires_at"] for grant in usable),
        )

    def _unusable(
        self, grant: Record, principal: str, request: dict[str, Any], now: str
    ) -> str | None:
        payload = grant["payload"]
        checks = (
            ("rights_unknown", request["operation"] in payload["operations"]),
            ("rights_not_verified", payload["verification"] == "VERIFIED" and not self._disowned(grant)
                and not self._related(grant["envelope"]["actor"]["id"], [principal])),
            ("rights_expired", now < payload["expires_at"]),
            ("rights_not_yet_valid", now >= payload["not_before"]),
            ("principal_not_covered", principal in payload["principals"]),
            ("purpose_not_covered", request["declared_purpose"] in payload["purposes"]),
            ("audience_not_covered", _AUDIENCES.index(request["audience"])
                <= _AUDIENCES.index(payload["audience"])),
        )
        return next((reason for reason, passed in checks if not passed), None)
