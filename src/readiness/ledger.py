"""Decide which level stands now. Nothing here is stored as true: every question is asked again.

A level needs an owner's claim, one independently accepted verdict per requirement, each resting on
something observed on the real system, an independent review of exactly those verdicts, and every level below. An event freezes. Resolving it lifts
the freeze but restores nothing: a new claim must name the event.
"""

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, canonical, load, reference, seal, sha256
from reviewer import DOMAINS, Assessment, Register
from reviewer.statements import Statements
from verifier import DECISION, Verifier, used, verdict_subject

from .improvement import require_improvement

CLAIM = "readiness.claim"
EVENT = "readiness.event"
OBSERVATION = "readiness.observation"
RESOLUTION = "readiness.resolution"
ROLLBACK = "readiness.rollback"
CRITERIA: dict[str, Any] = json.loads((Path(__file__).parent / "criteria.json").read_bytes())

_ROLES = {
    CLAIM: "policy_owner", EVENT: "qualification_reporter", RESOLUTION: "policy_owner", ROLLBACK: "policy_owner",
}
# Gates that no other result can make up for.
CRITICAL = ("critical_controls", "mandatory_calculations", "unauthorized_actions")
CARD = "scorecard.card"
MATRIX = "verdict.control_matrix"
# Records that decide a requirement by themselves.
_DECIDING = (CARD, MATRIX)
# From this level on the system proposes changes, so an unauthorized action always reaches it.
_ACTING = 2


# Practice, plans and tasks whose answers are public. Such a record never shows a level, whatever it is called.
_PRACTICE = (
    "eval_request.exposure", "eval_request.regression", "evaluation_planning.", "scorecard.practice", "scorecard.specialist_",
    "specialization.", "trial_replay.", "routing.evaluation", "routing.selection", "model.pilot_bundle", "model.pilot_preflight",
    "scorecard.cross_domain", "model_release.",
)
_EVIDENCE_LINKS = {"artifact", "evidence", "measurement", "observation", "result", "source"}


def claim_subject(product: str, domain: str, level: int) -> str:
    return f"readiness:{product}:{domain}:l{level}"


def verdict_scope(product: str, domain: str, requirement: str) -> str:
    """The verdict scope that can satisfy a requirement. Another scope's PASS does not count."""
    return f"{product}_{domain}_{requirement}"


def criteria_digest(criteria: Mapping[str, Any], level: int) -> str:
    """What a level asks for, as one digest. A claim names it, so that it ends when the requirements change."""
    return sha256(canonical(criteria["levels"][level]["requirements"]))


def _digest(record: Record) -> str:
    return str(record["envelope"]["digest"])


def _marked(value: Any) -> bool:
    """Whether any part of a record says that it was a mock or invented. One mock arm or stage is enough."""
    remaining = [value]
    while remaining:
        part = remaining.pop()
        if isinstance(part, Mapping):
            if (
                any(part.get(key) is True for key in ("synthetic", "mock", "simulated"))
                or part.get("basis") in ("synthetic", "emulated", "practice", "simulated")
                or part.get("source") == "practice"
                or part.get("status") in ("REHEARSAL_ONLY", "SIMULATED")
                or any(part.get(name) == "mock" for name in ("backend", "boundary", "hardware"))
            ):
                return True
            remaining.extend(part.values())
        elif isinstance(part, list):
            remaining.extend(part)
    return False


def invented(record: Record) -> bool:
    """Whether a record shows nothing about the real system: a fixture, a practice task, an exposed task or a mock."""
    envelope, payload = record["envelope"], record["payload"]
    names = (envelope["subject"]["id"], envelope["actor"]["id"], payload.get("run"))
    return (
        envelope["kind"].startswith(_PRACTICE) or envelope["purpose"] == "synthetic_test" or _marked(payload)
        or any(isinstance(name, str) and name.startswith(("synthetic:", "practice:")) for name in names)
    )


def passed(matrix: Mapping[str, Any]) -> bool:
    """All twelve controls, each once, with every case. One that was not assessed did not pass."""
    return [item["id"] for item in matrix["controls"]] == [f"c{number:02}" for number in range(1, 13)] and all(
        status == "PASSED" for item in matrix["controls"] for status in (item["status"], *(case["status"] for case in item["cases"]))
    )


@dataclass(frozen=True)
class _View:
    """Events and rollbacks as they stand during one question."""

    now: str
    platform: Mapping[str, str | None] | None
    """The hardware and model in use, as the caller states them. None means that nobody said."""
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
        view = self._view(now, payload.get("platform"))
        if self._open_events(product, domain, level, payload, view):
            raise ContractError("advancement_frozen")
        if not set(payload["acknowledges"]) <= {_digest(item) for item in (*view.events, *view.rollbacks)}:
            raise ContractError("unknown_acknowledgement")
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

    def require(
        self, product: str, domain: str, level: int, commits: Mapping[str, str], now: str,
        platform: Mapping[str, str | None] | None = None,
    ) -> None:
        """Refuse unless this level stands right now, on this platform. Call at the moment of use."""
        self._scope(product, domain, commits, platform)
        if type(level) is not int or level not in range(6):
            raise ContractError("unknown_scope")
        if any(item["state"] != "QUALIFIED" for item in self._levels(product, domain, commits, self._view(now, platform), level + 1)):
            raise ContractError("not_qualified")

    def isolated(self, now: str) -> dict[str, str]:
        """Model arms to take out of service, for ``routing.route(reverted=…)``."""
        view = self._view(now)
        return {
            arm: item["payload"]["event"]
            for item in view.events if _digest(item) in view.open for arm in item["payload"]["arms"]
        }

    def status(
        self, product: str, domain: str, commits: Mapping[str, str], now: str,
        platform: Mapping[str, str | None] | None = None,
    ) -> Record:
        self._scope(product, domain, commits, platform)
        view = self._view(now, platform)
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
                "schema_version": "1.1.0", "product": product, "domain": domain, "commits": dict(commits),
                "platform": None if platform is None else dict(platform),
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
                "authority_revoked", "critical_regression", "evidence_withdrawn", "expired", "hardware_changed",
                "model_changed", "source_commit_changed", "unauthorized_action",
            ],
        )

    def requirements(
        self, product: str, domain: str, commits: Mapping[str, str], now: str,
        platform: Mapping[str, str | None] | None = None,
    ) -> list[dict[str, Any]]:
        """Each requirement and what its newest verdict says now. A list of work, not a permission.

        ``satisfied`` still leaves the owner's claim and the independent review of all verdicts together.
        """
        self._scope(product, domain, commits, platform)
        rows = []
        for rule in self.criteria["levels"]:
            for item in rule["requirements"]:
                subject = verdict_subject(verdict_scope(product, domain, item["id"]), commits[item["about"]])
                verdict = self.records.head(DECISION, subject)
                state = "no_verdict"
                if verdict is not None:
                    try:
                        claim = {"product": product, "domain": domain, "commits": commits}
                        self._met(_digest(verdict), claim, item, platform, now)
                        state = "satisfied"
                    except ContractError as error:
                        state = error.code
                rows.append({
                    "level": rule["level"], "requirement": item["id"], "about": item["about"], "issues": item["issues"],
                    "state": state, "verdict": _digest(verdict) if verdict else None,
                })
        return rows

    # Rules

    def _view(self, now: str, platform: Mapping[str, str | None] | None = None) -> _View:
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
            now, platform, events, frozenset(map(_digest, events)) - resolved, tuple(self.records.history(ROLLBACK)),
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
        if "platform" not in payload:
            raise ContractError("platform_not_stated")
        if payload.get("criteria") != criteria_digest(self.criteria, payload["level"]):
            raise ContractError("criteria_changed")  # A requirement can keep its name and ask for something else.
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
            self._met(digest, payload, needed[name], view.platform, now)
        self._reviewed(payload["review"], set(given.values()), payload["domain"], record["envelope"]["actor"]["id"], now)

    @staticmethod
    def _bound(stated: Mapping[str, str | None], item: Mapping[str, Any], platform: Mapping[str, str | None] | None) -> None:
        """What a requirement was shown on is still what is in use. Not knowing counts as another one."""
        for part in item.get("binds", ()):
            if platform is None or platform[part] is None:
                raise ContractError(f"{part}_unknown")
            if stated[part] != platform[part]:
                raise ContractError(f"{part}_changed")

    def _met(
        self, digest: str, claim: Mapping[str, Any], item: Mapping[str, Any], platform: Mapping[str, str | None] | None, now: str,
    ) -> None:
        """One requirement holds: a verdict for it, on something real, that still fits what is in use."""
        self._verdict(digest, claim, item["id"], item["about"], now)
        records, invalid = self._read(digest)
        self._scored(records, item.get("card"), claim["product"])
        if item.get("matrix"):
            self._controlled(records, claim["commits"][item["about"]])
        if invalid:
            raise ContractError("invalid_evidence_record")
        observation = self._observed(records, claim, item)
        self._bound(observation["platform"], item, platform)
        if rounds := item.get("paired_rounds"):
            require_improvement(
                (records[name] for name in observation["sources"]), rounds, observation["platform"]["hardware"], now,
                min_confidence=item["min_confidence_percent"],
            )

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

    def _read(self, digest: str) -> tuple[dict[str, Record | None], bool]:
        """The artifacts of a verdict, by digest. None is a file that is there but is not a record, such as a log.

        Only an artifact the verifier fetched and checked is read. One that cannot be fetched now is left out.
        """
        verdict = self.records.get(digest)
        assert verdict is not None  # Checked just before.
        found: dict[str, Record | None] = {}
        invalid = False
        for item in verdict["envelope"]["inputs"]:
            data = self.artifacts(item["digest"]) if item["role"] == "artifact" else None
            if data is None or sha256(data) != item["digest"]:
                continue
            try:
                found[item["digest"]] = load(data)
            except ContractError:
                # A JSON report may be an unsealed measurement log. A record envelope, however, must validate.
                try:
                    log = json.loads(data)
                except (ValueError, RecursionError):
                    if data.lstrip().startswith(b'{"envelope"'):
                        invalid = True
                        continue
                else:
                    if isinstance(log, Mapping) and "envelope" in log:
                        invalid = True
                        continue
                    if _marked(log):
                        raise ContractError("synthetic_evidence_only")
                found[item["digest"]] = None
        return found, invalid

    @staticmethod
    def _one(records: Iterable[Record | None], kind: str, name: str) -> Record:
        found = [record for record in records if record is not None and record["envelope"]["kind"] == kind]
        if len(found) != 1:
            raise ContractError(f"{name}_ambiguous" if found else f"{name}_missing")
        return found[0]

    def _observed(self, records: Mapping[str, Record | None], claim: Mapping[str, Any], item: Mapping[str, Any]) -> dict[str, Any]:
        """Exactly one observation, of this requirement at this commit, on the real system, with all its sources.

        A test on invented data shows that code works. It never shows that a level is reached.
        """
        record = self._one(records.values(), OBSERVATION, "observation")
        body: dict[str, Any] = record["payload"]
        if (
            body["scope"] != verdict_scope(claim["product"], claim["domain"], item["id"])
            or body["commit"] != claim["commits"][item["about"]]
        ):
            raise ContractError("observation_out_of_scope")
        if _digest(record) in body["sources"] or not set(body["sources"]) <= records.keys():
            raise ContractError("observation_incomplete")
        self._operational_sources(record, body["sources"], records)
        # What decides the requirement has to be among the sources, or it was shown on something else.
        for name, source in records.items():
            if source is not None and source["envelope"]["kind"] in _DECIDING and name not in body["sources"]:
                raise ContractError("observation_incomplete")
        return body

    def _operational_sources(self, observation: Record, sources: list[str], records: Mapping[str, Record | None]) -> None:
        """Check evidence-bearing links in the verdict's artifacts by raw and envelope digest."""
        named = {**records, **{_digest(item): item for item in records.values() if item is not None}}
        pending = [_digest(observation), *sources]
        checked: set[str] = set()
        while pending:
            digest = pending.pop()
            if digest not in named:
                raise ContractError("observation_incomplete")
            record = named[digest]
            canonical_digest = _digest(record) if record is not None else digest
            if canonical_digest in checked:
                continue
            checked.add(canonical_digest)
            if record is None:
                continue
            if self.store.is_revoked(canonical_digest):
                raise ContractError("evidence_withdrawn")
            if invented(record):
                raise ContractError("synthetic_evidence_only")
            pending.extend(
                item["digest"] for item in record["envelope"]["inputs"]
                if item["role"] in _EVIDENCE_LINKS or item["digest"] in named and item["role"] != "supersedes"
            )

    def _controlled(self, records: Mapping[str, Record | None], commit: str) -> None:
        """Every control passed, one by one, at this commit. Nothing is averaged."""
        body = self._one(records.values(), MATRIX, "control_matrix")["payload"]
        about = body["subject"]
        if about is None or (about["repository"], about["commit"]) != (self.criteria["repositories"]["model"], commit):
            raise ContractError("control_matrix_out_of_scope")
        if not passed(body):
            raise ContractError("controls_not_passed")

    def _scored(self, records: Mapping[str, Record | None], wanted: Mapping[str, Any] | None, product: str) -> None:
        """A score requirement needs a scorecard that says so, not only a verdict about one."""
        if wanted is None:
            return
        card, level = self._one(records.values(), CARD, "scorecard")["payload"], wanted["level"]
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
        reviewed = set(body["evidence"])
        verdicts = {
            digest for digest in reviewed
            if (record := self.records.get(digest)) is not None and record["envelope"]["kind"] == DECISION
        }
        if not evidence <= reviewed or verdicts - evidence:
            raise ContractError("review_covers_other_evidence")
        if domain not in body["domains"]:
            raise ContractError("review_domain_missing")
        self._apart(owner, found)
        # The register knows the authors of the change. Whoever ran the checks may be someone else.
        reviewers = self.authority.store.controllers(item["envelope"]["actor"]["id"] for item in found.used)
        if reviewers & self.authority.store.controllers(self._makers(evidence)):
            raise ContractError("reviewer_made_the_evidence")

    def _makers(self, verdicts: Iterable[str]) -> set[str]:
        """Who produced, collected or verified the evidence behind these verdicts."""
        found: set[str] = set()
        for digest in verdicts:
            verdict = self.records.get(digest)
            assert verdict is not None  # Checked just before.
            body = verdict["payload"]
            found.add(verdict["envelope"]["actor"]["id"])
            if "evidence" in body:
                found |= {item["producer"] for item in body["evidence"]} | {body["collector"]} - {None}
            else:  # An older verdict does not say who had which role.
                found |= {item for item in body["parties"] if not item.startswith("key:")}
        return found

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
    def _scope(product: Any, domain: Any, commits: Any, platform: Any = None) -> None:
        if (
            product not in ("core", "os") or not isinstance(domain, str) or domain not in DOMAINS
            or not isinstance(commits, Mapping) or set(commits) != {"model", "product"}
            or not (platform is None or isinstance(platform, Mapping) and set(platform) == {"hardware", "model"})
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
