"""Synthetic evidence for the verifier. No real run, artifact or reviewer appears here."""

from typing import Any

from fzkml_common import Record, sha256
from reviewer_support import HEAD, IDS, REPOSITORY, ReviewWorld
from trust_boundary import Principal
from trust_support import LATER, T0, T1
from verifier import Verifier

SUBJECT = {"repository": REPOSITORY, "commit": HEAD}
LOG = b"synthetic: 12 checks, 0 failures\n"
YEAR = 31_536_000
POLICY_ID = "synthetic:policy:unit"
EVIDENCE_POLICY = {"max_age_seconds": YEAR, "environment": "hosted"}

PARTIES = {
    "producer": Principal("ci:producer", "execution", frozenset({"evidence_producer"}), "org-w", LATER),
    "second": Principal("ci:second", "execution", frozenset({"evidence_producer"}), "org-w", LATER),
    "collector": Principal("ci:collector", "execution", frozenset({"evidence_collector"}), "org-w", LATER),
    "verifier": Principal("governance:verifier", "governance", frozenset({"verifier"}), "org-v", LATER),
    "twin": Principal("governance:twin", "governance", frozenset({"verifier"}), "org-w", LATER),
    "both": Principal("ci:both", "execution", frozenset({"evidence_producer", "evidence_collector"}), "org-w", LATER),
    "kin": Principal("governance:kin", "governance", frozenset({"verifier"}), "org-c", LATER),
}
IDS.update({name: person.id for name, person in PARTIES.items()})


class VerdictWorld(ReviewWorld):
    """One policy with two requirements, a full inventory, and an approved review of the evidence."""

    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        super().__init__(store, ledger)
        for name, person in PARTIES.items():
            self.authority.enroll(person, name, name.encode().ljust(32, b"-"), LATER)
        self.verifier = Verifier(self.authority, self.register, IDS["verifier"])
        self.policy = self.set_policy()

    def set_policy(self, **changes: Any) -> Any:
        payload = {
            "scope": "unit", "repository": REPOSITORY,
            "requirements": [{"id": "tests_pass", **EVIDENCE_POLICY}, {"id": "schemas_closed", **EVIDENCE_POLICY}],
            "review_domains": ["governance"], "not_before": T0, "expires_at": LATER,
        }
        statement = self.tell("owner", "verdict.policy", "policy_owner", POLICY_ID, {**payload, **changes})
        self.store.records.append(statement["record"])
        return statement

    def evidence(self, requirement: str = "tests_pass", by: str = "producer", **changes: Any) -> Any:
        payload = {
            "scope": "unit", "requirement": requirement, "subject": SUBJECT, "environment": "hosted",
            "run": {"id": f"run-{requirement}", "attempt": 1, "job": "checks"},
            "state": "completed", "conclusion": "success",
            "artifacts": [{"name": "log", "digest": sha256(LOG), "bytes": len(LOG)}], "observed_at": T0,
        }
        return self.tell(by, "verdict.evidence", "evidence_producer", f"synthetic:evidence:{requirement}", {**payload, **changes})

    def inventory(self, evidence: list[Any], by: str = "collector", **changes: Any) -> Any:
        items = sorted({item["record"]["envelope"]["digest"] for item in evidence})
        payload = {
            "scope": "unit", "subject": SUBJECT, "pages_expected": 2,
            "pages": [{"index": index, "digest": sha256(b"page %d" % index)} for index in (1, 2)],
            "truncated": False, "items_expected": len(items), "items": items,
        }
        return self.tell(by, "verdict.inventory", "evidence_collector", "synthetic:inventory:unit", {**payload, **changes})

    def complete(self) -> list[Any]:
        return [self.evidence("tests_pass"), self.evidence("schemas_closed")]

    def review_of(self, evidence: list[Any], outcome: str = "PASS", **changes: Any) -> str:
        """Appoint once, then ask for and record a review that covers this evidence."""
        digests = sorted({item["record"]["envelope"]["digest"] for item in evidence})
        if self.store.records.head("reviewer.appointment", f"reviewer:appointment:{IDS['reviewer']}") is None:
            self.register.appoint(self.appointment("reviewer"), T0)
        request = self.register.request(self.request(evidence=digests, **changes), T0)
        self.register.decide(self.decision(evidence=digests, outcome=outcome), T1)
        return str(request["envelope"]["subject"]["id"])

    def judge(self, evidence: list[Any] | None = None, **changes: Any) -> Record:
        evidence = self.complete() if evidence is None else evidence
        options: dict[str, Any] = {
            "current_commit": HEAD, "evidence": evidence, "artifacts": {sha256(LOG): LOG}, "now": T1,
        }
        if "inventory" not in changes:
            options["inventory"] = self.inventory(evidence)
        if "review" not in changes:
            options["review"] = self.review_of(evidence)
        verifier = changes.pop("verifier", self.verifier)
        return verifier.decide(changes.pop("policy", self.policy), changes.pop("subject", SUBJECT), **{**options, **changes})
