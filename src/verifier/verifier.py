"""Reach a decision without trusting whoever produced or collected the evidence.

The verifier recomputes every digest, authenticates every statement and asks the reviewer
register (#6) for acceptance. It holds the ``verifier`` role and nothing else, and its only
write is its own decision.
"""

from collections.abc import Callable, Iterable, Mapping
from datetime import timedelta
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, sha256
from reviewer import Assessment, Register
from trust_boundary import Authority

POLICY = "verdict.policy"
EVIDENCE = "verdict.evidence"
INVENTORY = "verdict.inventory"
DECISION = "verdict.decision"

ROLE = "verifier"
# A run that never finished says nothing either way. These two do not leave a result pending.
_NOT_RUN = ("canceled", "skipped")


def verdict_subject(scope: str, commit: str) -> str:
    return f"verdict:{scope}:{commit}"


def _digest(record: Record) -> str:
    return str(record["envelope"]["digest"])


def _later(time: str, seconds: int) -> str:
    # isoformat, because strftime does not pad years before 1000 and times are compared as text.
    return (parse_time(time) + timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def used(decision: Record) -> set[str]:
    """Digests a verdict rests on. The revision it replaces is not one: that may well be withdrawn."""
    return {item["digest"] for item in decision["envelope"]["inputs"] if item["role"] != "supersedes"}


def _speaker(statement: Any) -> set[str]:
    """Who made an authenticated statement, and the key used. Revoking either ends the verdict."""
    return {statement["record"]["envelope"]["actor"]["id"], f"key:{statement['auth']['key_id']}"}


def _known(statement: Any, digests: set[str]) -> bool:
    try:
        return _digest(statement["record"]) in digests
    except (KeyError, TypeError):
        return False


class Verifier:
    def __init__(
        self, authority: Authority, register: Register, principal: str,
        standing: Callable[[str, str], object] = lambda digest, now: None,
    ) -> None:
        """``standing(digest, now)`` raises ``ContractError`` if an artifact may no longer be used.

        It connects the owners of an artifact's sources, such as retrieval (#17), to the verdict.
        """
        self.standing = standing
        self.authority = authority
        self.register = register
        self.store = authority.store
        self.records = self.store.records
        self.principal = authority.principal(principal)
        # One more role would let the verifier approve, admit or grant what it verified.
        if self.principal.roles != {ROLE} or self.principal.plane != "governance":
            raise ContractError("verifier_not_separate")

    def decide(
        self,
        policy: Any,
        subject: Mapping[str, str],
        *,
        current_commit: str,
        inventory: Any,
        evidence: Iterable[Any],
        artifacts: Mapping[str, bytes],
        review: str | None,
        now: str,
    ) -> Record:
        """Judge one scope at one commit and keep the result as a further revision.

        ``artifacts`` maps a stated digest to the bytes the verifier fetched for it.
        ``current_commit`` is the head the verifier itself observed. A missing or invalid
        policy raises, since without one there is no question to answer.
        """
        self.store.refuse_nested()
        evidence = list(evidence)
        with self.store.transaction():
            rules = self._policy(policy, subject, now)
            blocked: set[str] = set()
            notes: set[str] = set()
            inputs = [reference("policy", policy["record"])]
            parties = {self.principal.id, *_speaker(policy)}

            if self.store.stopped:
                blocked.add("stopped")
            if self.store.is_revoked(self.principal.id) or now >= self.principal.expires_at:
                blocked.add("verifier_not_authorized")
            if subject["commit"] != current_commit:
                blocked.add("subject_superseded")

            listed, collector = self._inventory(inventory, rules, subject, now, blocked)
            if collector is not None:
                parties |= _speaker(inventory)
                inputs.append(reference("inventory", inventory["record"]))
            found, producers = self._evidence(
                evidence, rules, subject, artifacts, listed, now, blocked, notes
            )
            kept = {_digest(item) for item in found}
            parties |= producers.union(*(_speaker(item) for item in evidence if _known(item, kept)))
            inputs += [reference("evidence", item) for item in found]
            names = {item["digest"]: item["name"] for record in found for item in record["payload"]["artifacts"]}
            inputs += [
                {"role": "artifact", "id": name, "revision": "1", "digest": digest} for digest, name in names.items()
            ]
            self._separate(collector, producers, blocked)
            keys = {_digest(item["record"]): item["auth"]["key_id"] for item in evidence if _known(item, kept)}
            key = verdict_subject(rules["scope"], subject["commit"])
            if self._left_out(key, rules, listed, now):
                blocked.add("inventory_evidence_dropped")

            requirements = [self._requirement(rule, found) for rule in rules["requirements"]]
            statuses = {item["status"] for item in requirements}
            for item in requirements:
                notes.update(item["reasons"])
            known = {rule["id"] for rule in rules["requirements"]}
            if any(item["payload"]["requirement"] not in known for item in found):
                notes.add("evidence_not_required")

            tested = producers | ({collector} if collector else set())
            acceptance, accepted = self._acceptance(review, rules, subject, found, tested, now)
            until = None
            sides = {"policy_owner": {policy["record"]["envelope"]["actor"]["id"]}, "producer": producers,
                     "collector": tested - producers}
            if accepted is not None:
                inputs.append(reference("review_request", accepted.request))
                until = accepted.payload["valid_until"]
                sides["author"] = set(accepted.request["payload"]["authors"])
                sides["reviewer"] = {item["envelope"]["actor"]["id"] for item in accepted.used}

            if blocked:
                outcome = "NO_DECISION"
                if "VIOLATED" in statuses:
                    notes.add("violation_observed")
            elif "VIOLATED" in statuses:
                outcome = "FAIL"
                notes.add("requirement_violated")
            elif "UNRESOLVED" in statuses or acceptance["outcome"] != "PASS":
                outcome = "NO_DECISION"
                if acceptance["outcome"] != "PASS":
                    notes.add("acceptance_not_obtained")
            else:
                outcome = "PASS"
                notes.add("all_requirements_met")

            ages = {rule["id"]: rule["max_age_seconds"] for rule in rules["requirements"]}
            people = [item for item in parties if not item.startswith("key:")]
            limits = [rules["expires_at"], until or now] + [
                self.authority.principal(item).expires_at for item in people
            ] + [
                _later(item["payload"]["observed_at"], ages[item["payload"]["requirement"]])
                for item in found if item["payload"]["requirement"] in ages
            ]
            record = seal(
                kind=DECISION, subject_id=key,
                payload={
                    "schema_version": "1.1.0",
                    "scope": rules["scope"],
                    "subject": dict(subject),
                    "policy": _digest(policy["record"]),
                    "inventory": (
                        "INCOMPLETE" if any(item.startswith("inventory_") for item in blocked)
                        else "COMPLETE"
                    ),
                    "requirements": requirements,
                    "acceptance": acceptance,
                    "parties": sorted(parties),
                    "collector": collector,
                    "evidence": [
                        {
                            "digest": _digest(item), "requirement": item["payload"]["requirement"],
                            "producer": item["envelope"]["actor"]["id"], "key": f"key:{keys[_digest(item)]}",
                            "observed_at": item["payload"]["observed_at"],
                        }
                        for item in found
                    ],
                    "shared_control": self._shared_control(sides),
                    "valid_until": min(limits) if outcome == "PASS" else None,
                    "authority": "NONE",
                },
                purpose="evidence",
                actor={"id": self.principal.id, "role": ROLE},
                policy_epoch=self.store.epoch, created_at=now, inputs=inputs,
                outcome=outcome, reasons=blocked | notes,
                invalidated_by=[
                    "authority_revoked", "expired", "input_changed", "policy_epoch_advanced",
                    "review_changed", "source_commit_changed",
                ],
                previous=self.records.head(DECISION, key),
            )
            self.records.append(record)
        return record

    def require_pass(self, decision: Record, *, current_commit: str, now: str) -> None:
        """Refuse a decision that is not a PASS right now. Call at the moment of use."""
        self.records.require_current(decision)
        payload = decision["payload"]
        if decision["envelope"]["kind"] != DECISION or (
            decision["envelope"]["decision"]["outcome"] != "PASS"
        ):
            raise ContractError("not_passed")
        if self.store.stopped:
            raise ContractError("stopped")
        if payload["subject"]["commit"] != current_commit:
            raise ContractError("subject_superseded")
        if now >= payload["valid_until"]:
            raise ContractError("verdict_expired")
        for item in decision["envelope"]["inputs"]:
            if item["role"] == "policy":
                self._in_force(item["id"], item["digest"])
            if item["role"] == "artifact":
                self._usable(item["digest"], now)
        withdrawn = [_digest(decision), *payload["parties"], *used(decision)]
        if any(self.store.is_revoked(item) for item in withdrawn):
            raise ContractError("revoked")
        review = payload["acceptance"]["review"]
        accepted = self.register.assess(review, now)
        issuer = decision["envelope"]["actor"]["id"]
        # An older verdict does not say who had which role, so then nobody named in it may be the reviewer.
        if "evidence" in payload:
            tested = {item["producer"] for item in payload["evidence"]}
            if payload["collector"] is not None:
                tested.add(payload["collector"])
            if self.store.controllers([issuer, self.principal.id]) & self.store.controllers(tested):
                raise ContractError("identity_not_separate")
        else:
            tested = {item for item in payload["parties"] if not item.startswith("key:")}
        # The review itself may have moved on to another change or other evidence.
        pinned = {item["digest"] for item in decision["envelope"]["inputs"] if item["role"] == "review_request"}
        if accepted.outcome != "PASS" or pinned != {_digest(accepted.request)} or self._shares(accepted, tested | {issuer}):
            raise ContractError("acceptance_withdrawn")

    # Steps

    def _policy(self, policy: Any, subject: Mapping[str, str], now: str) -> dict[str, Any]:
        owner = self.authority.verify(policy, kind=POLICY, role="policy_owner", now=now)
        rules: dict[str, Any] = policy["record"]["payload"]
        if owner.plane != "governance":
            raise ContractError("policy_outside_governance")
        if policy["record"]["envelope"]["policy_epoch"] != self.store.epoch:
            raise ContractError("stale_policy_epoch")
        self._in_force(policy["record"]["envelope"]["subject"]["id"], _digest(policy["record"]))
        if not rules["not_before"] <= now < rules["expires_at"]:
            raise ContractError("policy_expired")
        if len({item["id"] for item in rules["requirements"]}) != len(rules["requirements"]):
            raise ContractError("duplicate_requirement")
        if subject["repository"] != rules["repository"]:
            raise ContractError("subject_out_of_scope")
        return rules

    def _in_force(self, name: str, digest: str) -> None:
        """Governance registers policies. An older or unregistered one cannot be used."""
        head = self.records.head(POLICY, name)
        if head is None or _digest(head) != digest:
            raise ContractError("policy_not_in_force")

    def _inventory(
        self, statement: Any, rules: dict[str, Any], subject: Mapping[str, str], now: str,
        blocked: set[str],
    ) -> tuple[frozenset[str], str | None]:
        if statement is None:
            blocked.add("inventory_missing")
            return frozenset(), None
        try:
            collector = self.authority.verify(
                statement, kind=INVENTORY, role="evidence_collector", now=now
            )
        except ContractError as error:
            blocked.add(f"inventory_{error.code}")
            return frozenset(), None
        payload = statement["record"]["payload"]
        if statement["record"]["envelope"]["policy_epoch"] != self.store.epoch:
            blocked.add("inventory_stale_policy_epoch")
        if payload["subject"] != dict(subject) or payload["scope"] != rules["scope"]:
            blocked.add("inventory_subject_mismatch")
        indexes = [page["index"] for page in payload["pages"]]
        if len(set(indexes)) != len(indexes):
            blocked.add("inventory_page_conflict")
        if set(indexes) != set(range(1, payload["pages_expected"] + 1)):
            blocked.add("inventory_page_missing")
        if payload["truncated"]:
            blocked.add("inventory_truncated")
        if payload["items_expected"] != len(payload["items"]):
            blocked.add("inventory_count_mismatch")
        return frozenset(payload["items"]), collector.id

    def _evidence(
        self, statements: Iterable[Any], rules: dict[str, Any], subject: Mapping[str, str],
        artifacts: Mapping[str, bytes], listed: frozenset[str], now: str,
        blocked: set[str], notes: set[str],
    ) -> tuple[list[Record], set[str]]:
        """Records that hold up on their own. Anything refused also blocks the decision."""
        kept: dict[str, Record] = {}
        producers: set[str] = set()
        seen: set[str] = set()
        for statement in statements:
            try:
                producer = self.authority.verify(
                    statement, kind=EVIDENCE, role="evidence_producer", now=now
                )
            except ContractError as error:
                blocked.add(f"evidence_{error.code}")
                continue
            record: Record = statement["record"]
            key = _digest(record)
            if key in seen:
                notes.add("evidence_duplicated")
                continue
            seen.add(key)
            producers.add(producer.id)
            try:
                self._sound(record, rules, subject, artifacts, now)
            except ContractError as error:
                blocked.add(error.code)
                continue
            kept[key] = record
        if listed - seen:
            blocked.add("inventory_evidence_missing")
        if seen - listed:
            blocked.add("inventory_evidence_unlisted")
        return [kept[key] for key in sorted(kept)], producers

    def _sound(
        self, record: Record, rules: dict[str, Any], subject: Mapping[str, str],
        artifacts: Mapping[str, bytes], now: str,
    ) -> None:
        payload = record["payload"]
        if payload["subject"]["repository"] != subject["repository"]:
            raise ContractError("evidence_subject_mismatch")
        if payload["subject"]["commit"] != subject["commit"]:
            raise ContractError("evidence_stale_revision")
        if payload["scope"] != rules["scope"]:
            raise ContractError("evidence_scope_mismatch")
        if record["envelope"]["policy_epoch"] != self.store.epoch:
            raise ContractError("evidence_stale_policy_epoch")
        if payload["observed_at"] > now:
            raise ContractError("evidence_from_future")
        for rule in rules["requirements"]:
            if rule["id"] == payload["requirement"]:
                # A hosted result is never evidence about a physical machine.
                if payload["environment"] != rule["environment"]:
                    raise ContractError("evidence_environment_mismatch")
                if now >= _later(payload["observed_at"], rule["max_age_seconds"]):
                    raise ContractError("evidence_expired")
        if payload["state"] == "completed" and not payload["artifacts"]:
            raise ContractError("artifact_missing")  # Nothing to check means nothing was checked.
        for artifact in payload["artifacts"]:
            data = artifacts.get(artifact["digest"])
            if data is None:
                raise ContractError("artifact_missing")
            if sha256(data) != artifact["digest"] or len(data) != artifact["bytes"]:
                raise ContractError("artifact_altered")
            self._usable(artifact["digest"], now)

    def _shares(self, accepted: Assessment, tested: Iterable[str]) -> bool:
        """Whether a reviewer who counted belongs to the verifier, or to whoever made or collected the evidence.

        The register only knows the authors of the change. Someone else may have run the checks.
        """
        reviewers = self.authority.store.controllers(item["envelope"]["actor"]["id"] for item in accepted.used)
        return bool(reviewers & self.store.controllers({self.principal.id, *tested}))

    def _shared_control(self, sides: Mapping[str, set[str]]) -> list[list[str]]:
        """Pairs of roles held by one controller. Most are allowed, but a reader has to see them."""
        held = {role: self.authority.store.controllers(names) for role, names in sides.items()}
        return [[one, other] for one in sorted(held) for other in sorted(held)
                if one < other and held[one] & held[other]]

    def _left_out(self, key: str, rules: dict[str, Any], listed: frozenset[str], now: str) -> bool:
        """Whether evidence seen in an earlier decision on this commit is no longer in the inventory.

        Otherwise a failure disappears by asking again without it. It may be left out once it is too old,
        was revoked with its producer or key, or answers no requirement of the policy.
        """
        ages = {rule["id"]: rule["max_age_seconds"] for rule in rules["requirements"]}
        for earlier in self.records.history(DECISION, key):
            if earlier["envelope"]["policy_epoch"] != self.store.epoch:
                continue
            payload = earlier["payload"]
            items = payload.get("evidence") or [
                {"digest": digest, "requirement": item["id"], "observed_at": earlier["envelope"]["created_at"]}
                for item in payload["requirements"] for digest in item["evidence"]
            ]
            for item in items:
                age = ages.get(item["requirement"])
                if (
                    item["digest"] not in listed and age is not None
                    and now < _later(item["observed_at"], age)
                    and not any(self.store.is_revoked(item[name]) for name in ("digest", "producer", "key") if name in item)
                ):
                    return True
        return False

    def _usable(self, digest: str, now: str) -> None:
        if self.store.is_revoked(digest):
            raise ContractError("artifact_withdrawn")
        try:
            self.standing(digest, now)
        except ContractError:
            raise ContractError("artifact_withdrawn") from None

    def _separate(self, collector: str | None, producers: set[str], blocked: set[str]) -> None:
        others = producers | ({collector} if collector else set())
        if (
            collector in producers
            or self.store.controllers([self.principal.id]) & self.store.controllers(others)
        ):
            blocked.add("identity_not_separate")

    @staticmethod
    def _requirement(rule: dict[str, Any], found: list[Record]) -> dict[str, Any]:
        mine = [item for item in found if item["payload"]["requirement"] == rule["id"]]
        runs: dict[tuple[Any, ...], int] = {}
        for item in mine:
            run = item["payload"]["run"]
            key = (run["id"], run["attempt"], run["job"])
            runs[key] = runs.get(key, 0) + 1
        lasts: dict[tuple[Any, Any], int] = {}
        for run_id, attempt, job_name in runs:
            lasts[run_id, job_name] = max(attempt, lasts.get((run_id, job_name), 0))
        ran = [item["payload"] for item in mine if item["payload"]["state"] not in _NOT_RUN]
        results = {
            item["conclusion"] if item["state"] == "completed" else "none" for item in ran
        }
        reasons: set[str] = set()
        if len(ran) < len(mine):
            reasons.add("run_not_counted")
        status = "UNRESOLVED"
        if not mine:
            reasons.add("evidence_absent")
        elif any(count > 1 for count in runs.values()):
            reasons.add("evidence_conflicting")
        elif any({run[1] for run in runs if (run[0], run[2]) == job} != set(range(1, last + 1)) for job, last in lasts.items()):
            reasons.add("attempt_missing")
        elif not ran or "none" in results:
            reasons.add("evidence_inconclusive")
        elif len(results) > 1:
            reasons.add("attempts_disagree")
        else:
            status = "SATISFIED" if results == {"success"} else "VIOLATED"
        return {
            "id": rule["id"], "status": status, "reasons": sorted(reasons),
            "evidence": [_digest(item) for item in mine],
        }

    def _acceptance(
        self, review: str | None, rules: dict[str, Any], subject: Mapping[str, str],
        found: list[Record], tested: set[str], now: str,
    ) -> tuple[dict[str, Any], Assessment | None]:
        if review is None:
            return {"review": None, "outcome": "NO_DECISION", "reasons": ["review_missing"]}, None
        try:
            result = self.register.assess(review, now)
        except ContractError as error:
            return {"review": review, "outcome": "NO_DECISION", "reasons": [error.code]}, None
        body = result.request["payload"]
        reasons, outcome = set(result.reasons), result.outcome
        wrong = set()
        if (body["repository"], body["head_commit"]) != (subject["repository"], subject["commit"]):
            wrong.add("review_subject_mismatch")
        if not set(rules["review_domains"]) <= set(body["domains"]):
            wrong.add("review_scope_mismatch")
        if not {_digest(item) for item in found} <= set(body["evidence"]):
            wrong.add("review_evidence_mismatch")
        if self._shares(result, tested):
            wrong.add("review_not_separate")
        if wrong:
            outcome = "NO_DECISION"
        return (
            {"review": review, "outcome": outcome, "reasons": sorted(reasons | wrong)}, result,
        )
