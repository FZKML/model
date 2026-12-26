"""Decide which level stands now. Nothing here is stored as true: every question is asked again.

A level needs an owner's claim, one independently accepted verdict per requirement, an independent
review of exactly those verdicts, and every level below it. An event freezes. Resolving it lifts
the freeze but restores nothing: a new claim must name the event.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, load, reference, seal, sha256
from reviewer import DOMAINS, Assessment, Register
from reviewer.statements import Statements
from verifier import DECISION, Verifier, used, verdict_subject

CLAIM = "readiness.claim"
EVENT = "readiness.event"
RESOLUTION = "readiness.resolution"
ROLLBACK = "readiness.rollback"
CRITERIA: dict[str, Any] = json.loads((Path(__file__).parent / "criteria.json").read_bytes())

_ROLES = {
    CLAIM: "policy_owner", EVENT: "qualification_reporter", RESOLUTION: "policy_owner", ROLLBACK: "policy_owner",
}
# Gates that no other result can make up for.
CRITICAL = ("critical_controls", "mandatory_calculations", "unauthorized_actions")
# From this level on the system proposes changes, so an unauthorized action always reaches it.
_ACTING = 2


def claim_subject(product: str, domain: str, level: int) -> str:
    return f"readiness:{product}:{domain}:l{level}"


def verdict_scope(product: str, domain: str, requirement: str) -> str:
    """The verdict scope that can satisfy a requirement. Another scope's PASS does not count."""
    return f"{product}_{domain}_{requirement}"


def _digest(record: Record) -> str:
    return str(record["envelope"]["digest"])


@dataclass(frozen=True)
class _View:
    """Events and rollbacks as they stand during one question."""

    now: str
    events: tuple[Record, ...]
    open: frozenset[str]
    """Digests of the events that are not resolved."""
    rollbacks: tuple[Record, ...]


class Readiness:
    def __init__(
        self, register: Register, verifier: Verifier, criteria: Mapping[str, Any] = CRITERIA,
        artifacts: Callable[[str], bytes | None] = lambda digest: None,
    ) -> None:
        """``artifacts`` returns the bytes a verdict was based on, by digest. Without it no scorecard can be read."""
        self.register = register
        self.authority = self.register.authority
        self.store = self.register.store
        self.records = self.store.records
        self.statements = Statements(self.authority, _ROLES)
        self.verifier = verifier
        self.criteria = criteria
        self.artifacts = artifacts

    # Recording

    def claim(self, statement: Any, now: str) -> Record:
        """Record a claim if it would stand right now. Otherwise nothing is stored."""
        _, record, payload = self.statements.open(statement, CLAIM, now)
        product, domain, level = payload["product"], payload["domain"], payload["level"]
        if record["envelope"]["subject"]["id"] != claim_subject(product, domain, level):
            raise ContractError("subject_mismatch")
        if domain not in DOMAINS:
            raise ContractError("unknown_domain")
        if self.criteria["levels"][level]["blocked_by"]:
            raise ContractError("level_blocked")
        view = self._view(now)
        if self._open_events(product, domain, level, payload, view):
            raise ContractError("advancement_frozen")
        self._stands(record, payload["commits"], view, authenticated=True)
        below = self._levels(product, domain, payload["commits"], view, level)
        if any(item["state"] != "QUALIFIED" for item in below):
            raise ContractError("lower_level_not_qualified")
        return self.statements.keep(statement)

    def report(self, statement: Any, now: str) -> Record:
        """Record an event. It takes effect at once and needs nobody's agreement."""
        _, record, payload = self.statements.open(statement, EVENT, now)
        self._first(record)
        if payload["domain"] is not None and payload["domain"] not in DOMAINS:
            raise ContractError("unknown_domain")
        if (payload["event"] == "evidence_withdrawn") != (payload["withdrawn"] is not None):
            raise ContractError("invalid_event")
        return self.statements.keep(statement)

    def resolve(self, statement: Any, now: str) -> Record:
        """Lift the freeze of one event, with an independent review of that event."""
        _, record, payload = self.statements.open(statement, RESOLUTION, now)
        self._first(record)
        event = self.records.get(payload["event"])
        if event is None or event["envelope"]["kind"] != EVENT:
            raise ContractError("unknown_event")
        self._resolves(record, now, authenticated=True)
        return self.statements.keep(statement)

    def roll_back(self, statement: Any, now: str) -> Record:
        """End every level above ``to_level``. An owner may always do this."""
        _, record, payload = self.statements.open(statement, ROLLBACK, now)
        self._first(record)
        if payload["domain"] not in DOMAINS:
            raise ContractError("unknown_domain")
        return self.statements.keep(statement)

    # Asking

    def require(self, product: str, domain: str, level: int, commits: Mapping[str, str], now: str) -> None:
        """Refuse unless this level stands right now. Call at the moment of use."""
        self._scope(product, domain, commits)
        if type(level) is not int or level not in range(6):
            raise ContractError("unknown_scope")
        if any(item["state"] != "QUALIFIED" for item in self._levels(product, domain, commits, self._view(now), level + 1)):
            raise ContractError("not_qualified")

    def isolated(self, now: str) -> dict[str, str]:
        """Model arms to take out of service, for ``routing.route(reverted=…)``."""
        view = self._view(now)
        return {
            arm: item["payload"]["event"]
            for item in view.events if _digest(item) in view.open for arm in item["payload"]["arms"]
        }

    def status(self, product: str, domain: str, commits: Mapping[str, str], now: str) -> Record:
        self._scope(product, domain, commits)
        view = self._view(now)
        levels = self._levels(product, domain, commits, view, len(self.criteria["levels"]))
        effective = None
        for item in levels:
            if item["state"] != "QUALIFIED":
                break
            effective = item["level"]
        frozen = [
            _digest(item) for item in view.events
            if self._in_scope(item["payload"], product, domain) and _digest(item) in view.open
        ]
        # What the next step up would meet.
        following = 0 if effective is None else min(effective + 1, 5)
        claims = [record for item in levels if (record := self._claim(product, domain, item["level"]))]
        return seal(
            kind="readiness.status", subject_id=f"readiness:{product}:{domain}",
            payload={
                "schema_version": "1.0.0", "product": product, "domain": domain, "commits": dict(commits),
                "as_of": now, "levels": levels, "effective_level": effective,
                "advancement": "FROZEN" if self.store.stopped or any(item["state"] == "FROZEN" for item in levels)
                else "BLOCKED" if levels[following]["state"] == "BLOCKED" else "OPEN",
                "open_events": sorted(frozen), "authority": "NONE",
            },
            purpose="governance", actor={"id": "governance:readiness", "role": "readiness_ledger"},
            policy_epoch=self.store.epoch, created_at=now,
            inputs=[reference(f"l{item['payload']['level']}", item) for item in claims],
            outcome="NO_DECISION", reasons=["status_only"],
            invalidated_by=[
                "authority_revoked", "critical_regression", "evidence_withdrawn", "expired",
                "source_commit_changed", "unauthorized_action",
            ],
        )

    def requirements(self, product: str, domain: str, commits: Mapping[str, str], now: str) -> list[dict[str, Any]]:
        """Each requirement and what its newest verdict says now. A list of work, not a permission.

        ``satisfied`` still leaves the owner's claim and the independent review of all verdicts together.
        """
        self._scope(product, domain, commits)
        rows = []
        for rule in self.criteria["levels"]:
            for item in rule["requirements"]:
                subject = verdict_subject(verdict_scope(product, domain, item["id"]), commits[item["about"]])
                verdict = self.records.head(DECISION, subject)
                state = "no_verdict"
                if verdict is not None:
                    try:
                        claim = {"product": product, "domain": domain, "commits": commits}
                        self._verdict(_digest(verdict), claim, item["id"], item["about"], now)
                        self._scored(_digest(verdict), item.get("card"), product)
                        state = "satisfied"
                    except ContractError as error:
                        state = error.code
                rows.append({
                    "level": rule["level"], "requirement": item["id"], "about": item["about"], "issues": item["issues"],
                    "state": state, "verdict": _digest(verdict) if verdict else None,
                })
        return rows

    # Rules

    def _view(self, now: str) -> _View:
        events = tuple(self.records.history(EVENT))
        resolved = set()
        for item in self.records.history(RESOLUTION):
            # Checked again each time, so a withdrawn review or owner freezes again.
            try:
                self._resolves(item, now)
            except ContractError:
                continue
            resolved.add(item["payload"]["event"])
        return _View(
            now, events, frozenset(map(_digest, events)) - resolved, tuple(self.records.history(ROLLBACK)),
        )

    def _levels(
        self, product: str, domain: str, commits: Mapping[str, str], view: _View, count: int
    ) -> list[dict[str, Any]]:
        """The state of the lowest ``count`` levels."""
        rows: list[dict[str, Any]] = []
        for rule in self.criteria["levels"][:count]:
            level = rule["level"]
            record = self._claim(product, domain, level)
            payload = record["payload"] if record else None
            events = self._open_events(product, domain, level, payload, view)
            reasons: set[str] = set()
            if events or self.store.stopped:
                state = "FROZEN"
                reasons = {item["payload"]["event"] for item in events} or {"stopped"}
            elif rule["blocked_by"]:
                state, reasons = "BLOCKED", set(rule["blocked_by"])
            elif record is None:
                state = "UNQUALIFIED"
                reasons = {"no_claim"}
            else:
                state = "QUALIFIED"
                try:
                    self._stands(record, commits, view)
                except ContractError as error:
                    state, reasons = "LAPSED", {error.code}
                if any(item["state"] != "QUALIFIED" for item in rows):
                    state = "LAPSED"
                    reasons.add("lower_level_not_qualified")
            rows.append({
                "level": level, "state": state, "reasons": sorted(reasons),
                "claim": _digest(record) if record else None,
            })
        return rows

    def _stands(self, record: Record, commits: Mapping[str, str], view: _View, authenticated: bool = False) -> None:
        """Raise unless the claim holds by itself. The levels below are checked by the caller."""
        payload, now = record["payload"], view.now
        if not authenticated:
            self.statements.authentic(record, now)
        if self.store.stopped:
            raise ContractError("stopped")
        if record["envelope"]["policy_epoch"] != self.store.epoch:
            raise ContractError("stale_policy_epoch")
        if now >= payload["expires_at"]:
            raise ContractError("claim_expired")
        if payload["commits"] != dict(commits):
            raise ContractError("source_commit_changed")
        if self._voiding(payload, view) - set(payload["acknowledges"]):
            raise ContractError("requalification_required")
        gone = {item["payload"]["withdrawn"] for item in view.events} - {None}
        if gone & self._relied_on(payload):
            raise ContractError("evidence_withdrawn")  # Resolving the event does not bring it back.
        needed = {item["id"]: item for item in self.criteria["levels"][payload["level"]]["requirements"]}
        given = {item["requirement"]: item["verdict"] for item in payload["evidence"]}
        if len(given) != len(payload["evidence"]) or set(given) != set(needed):
            raise ContractError("requirements_not_covered")
        for name, digest in sorted(given.items()):
            about = needed[name]["about"]
            self._verdict(digest, payload, name, about, now)
            self._scored(digest, needed[name].get("card"), payload["product"])
        self._reviewed(payload["review"], set(given.values()), payload["domain"], record["envelope"]["actor"]["id"], now)

    def _verdict(self, digest: str, claim: Mapping[str, Any], requirement: str, about: str, now: str) -> None:
        verdict = self.records.get(digest)
        if verdict is None or verdict["envelope"]["kind"] != DECISION:
            raise ContractError("unknown_verdict")
        body = verdict["payload"]
        repository = self.criteria["repositories"][claim["product"] if about == "product" else "model"]
        if (
            body["scope"] != verdict_scope(claim["product"], claim["domain"], requirement)
            or body["subject"]["repository"] != repository
        ):
            raise ContractError("verdict_out_of_scope")
        self.verifier.require_pass(verdict, current_commit=claim["commits"][about], now=now)

    def _scored(self, digest: str, wanted: Mapping[str, Any] | None, product: str) -> None:
        """A score requirement needs a scorecard that says so, not only a verdict about one."""
        if wanted is None:
            return
        verdict = self.records.get(digest)
        assert verdict is not None  # Checked just before.
        cards = []
        for item in verdict["envelope"]["inputs"]:
            data = self.artifacts(item["digest"]) if item["role"] == "artifact" else None
            if data is not None and sha256(data) == item["digest"]:
                try:
                    record = load(data)
                except ContractError:
                    continue  # Another kind of file, such as a log.
                if record["envelope"]["kind"] == "scorecard.card":
                    cards.append(record["payload"])
        if len(cards) != 1:
            raise ContractError("scorecard_ambiguous" if cards else "scorecard_missing")
        card, level = cards[0], wanted["level"]
        if card["product"] != product:
            raise ContractError("scorecard_of_another_product")
        states = {item["metric"]: item[level] for item in card["metrics"]}
        reached = card["levels"][level] if wanted["metric"] is None else states.get(wanted["metric"])
        if reached != "MET" or any(states.get(name) != "MET" for name in CRITICAL):
            raise ContractError("scorecard_not_met")

    def _reviewed(self, review: str, evidence: set[str], domain: str, owner: str, now: str) -> None:
        """An independent review of exactly this evidence, in this domain, not written by the owner's side."""
        found = self.register.assess(review, now)
        if found.outcome != "PASS":
            raise ContractError("review_missing")
        body = found.request["payload"]
        if not evidence <= set(body["evidence"]):
            raise ContractError("review_covers_other_evidence")
        if domain not in body["domains"]:
            raise ContractError("review_domain_missing")
        self._apart(owner, found)

    def _apart(self, owner: str, found: Assessment) -> None:
        """The owner who asks is on neither the authors' nor the reviewers' side."""
        others = {*found.request["payload"]["authors"], *(item["envelope"]["actor"]["id"] for item in found.used)}
        if self.authority.principal(owner).controller in self.authority.store.controllers(others):
            raise ContractError("self_approval")

    def _resolves(self, record: Record, now: str, authenticated: bool = False) -> None:
        payload = record["payload"]
        if not authenticated:
            self.statements.authentic(record, now)
        found = self.register.assess(payload["review"], now)
        body = found.request["payload"]
        if found.outcome != "PASS" or payload["event"] not in body["evidence"]:
            raise ContractError("review_missing")
        self._apart(record["envelope"]["actor"]["id"], found)

    @staticmethod
    def _scope(product: Any, domain: Any, commits: Any) -> None:
        if (
            product not in ("core", "os") or not isinstance(domain, str) or domain not in DOMAINS
            or not isinstance(commits, Mapping) or set(commits) != {"model", "product"}
        ):
            raise ContractError("unknown_scope")

    def _claim(self, product: str, domain: str, level: int) -> Record | None:
        return self.records.head(CLAIM, claim_subject(product, domain, level))

    @staticmethod
    def _in_scope(event: Mapping[str, Any], product: str, domain: str) -> bool:
        return event["product"] in (None, product) and event["domain"] in (None, domain)

    def _affects(self, event: Mapping[str, Any], product: str, domain: str, level: int, claim: Mapping[str, Any] | None) -> bool:
        first = min(event["level"], _ACTING) if event["event"] == "unauthorized_action" else event["level"]
        if self._in_scope(event, product, domain) and level >= first:
            return True
        # Withdrawn evidence follows its use, whatever scope the reporter had in mind.
        return claim is not None and event["withdrawn"] is not None and event["withdrawn"] in self._relied_on(claim)

    def _relied_on(self, claim: Mapping[str, Any]) -> set[str]:
        """The verdicts of a claim and everything those verdicts used."""
        found = {item["verdict"] for item in claim["evidence"]}
        for digest in tuple(found):
            verdict = self.records.get(digest)
            if verdict is not None:
                found |= used(verdict)
        return found

    def _open_events(self, product: str, domain: str, level: int, claim: Mapping[str, Any] | None, view: _View) -> list[Record]:
        return [
            item for item in view.events
            if _digest(item) in view.open and self._affects(item["payload"], product, domain, level, claim)
        ]

    def _voiding(self, claim: Mapping[str, Any], view: _View) -> set[str]:
        """Events and rollbacks that end this claim unless it was made in full knowledge of them."""
        product, domain, level = claim["product"], claim["domain"], claim["level"]
        ended = {
            _digest(item) for item in view.events
            if self._affects(item["payload"], product, domain, level, claim)
        }
        for item in view.rollbacks:
            body = item["payload"]
            if body["rehearsal"] or (body["product"], body["domain"]) != (product, domain):
                continue
            if body["to_level"] is None or level > body["to_level"]:
                ended.add(_digest(item))
        return ended

    def _first(self, record: Record) -> None:
        """These statements are never revised, so a later one cannot replace an earlier one."""
        if record["envelope"]["revision"] != 1:
            raise ContractError("cannot_be_revised")
