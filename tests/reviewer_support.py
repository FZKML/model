"""A synthetic review world. Nobody here is a real reviewer or appointment."""

from typing import Any

from fzkml_common import seal
from reviewer import Register, decision_subject, evidence_subject, reviewer_subject
from support import digest
from trust_boundary import Principal
from trust_support import LATER, PRINCIPALS, T0, World

REPOSITORY = "github.com/fzkml/model"
REVIEW = "synthetic:review:1"
HEAD, NEXT = "b" * 40, "c" * 40
EXPIRES = "2030-06-01T00:00:00Z"
EVIDENCE = [digest("e")]

REVIEWER = frozenset({"reviewer"})
PEOPLE = {
    "coordinator": Principal("governance:coordinator", "governance", frozenset({"review_coordinator"}), "org-a", LATER),
    "rights_expert": Principal("reviewer:rights", "governance", REVIEWER, "org-d", LATER),
    "maintainer": Principal("reviewer:maintainer", "governance", REVIEWER, "org-w", LATER),
    "assistant": Principal("reviewer:assistant", "governance", REVIEWER, "org-w", LATER),
    "colleague": Principal("reviewer:colleague", "governance", REVIEWER, "org-c", LATER),
}
IDS = {name: person.id for name, person in {**PRINCIPALS, **PEOPLE}.items()}


class ReviewWorld(World):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        super().__init__(store, ledger)
        for name, person in PEOPLE.items():
            self.authority.enroll(person, name, name.encode().ljust(32, b"-"), LATER)
        self.register = Register(self.authority)

    def tell(
        self, who: str, kind: str, role: str, subject: str, payload: dict[str, Any], **changes: Any
    ) -> Any:
        """A signed statement that continues the existing line of revisions, if there is one."""
        return self.authority.sign(who, seal(**{
            "kind": kind, "subject_id": subject, "payload": {"schema_version": "1.0.0", **payload},
            "purpose": "review", "actor": {"id": IDS[who], "role": role},
            "policy_epoch": self.store.epoch, "created_at": T0,
            "previous": self.store.records.head(kind, subject), **changes,
        }))

    def appointment(
        self, who: str, held: tuple[str, ...] = ("governance",), by: str = "owner", **changes: Any
    ) -> Any:
        payload = {
            "reviewer": IDS[who], "nature": "human", "capacity": "independent",
            "domains": list(held),
            "competence": [{"domain": item, "kind": "prior_review", "digest": digest("c")} for item in held],
            "status": "active", "not_before": T0, "expires_at": EXPIRES,
            "schema_version": "1.1.0", "scopes": [{"repository": name, "paths": None} for name in self.register.maps],
        }
        return self.tell(
            by, "reviewer.appointment", "policy_owner", reviewer_subject(IDS[who]), {**payload, **changes}
        )

    def conflict(self, who: str, against: str, by: str = "owner", **changes: Any) -> Any:
        payload = {"reviewer": IDS[who], "against": IDS[against], "nature": "employment", "status": "active"}
        subject = f"synthetic:conflict:{who}:{against}"
        return self.tell(by, "reviewer.conflict", "policy_owner", subject, {**payload, **changes})

    def request(self, *arguments: Any, **changes: Any) -> Any:
        """Shadows the capability request of the base class only when called without one."""
        if arguments:
            return super().request(*arguments, **changes)
        payload = {
            "repository": REPOSITORY, "base_commit": "a" * 40, "head_commit": HEAD,
            "diff_digest": digest("d"), "paths": ["src/verifier/decide.py"], "domains": ["governance"],
            "authors": [IDS["agent"]], "evidence": EVIDENCE,
        }
        return self.tell("coordinator", "reviewer.request", "review_coordinator", REVIEW, {**payload, **changes})

    def decision(self, who: str = "reviewer", outcome: str = "PASS", epoch: int | None = None, **changes: Any) -> Any:
        request = self.store.records.head("reviewer.request", REVIEW)
        payload = {
            "review": {"id": REVIEW, "digest": request["envelope"]["digest"]},
            "head_commit": request["payload"]["head_commit"], "diff_digest": request["payload"]["diff_digest"],
            "basis": "independent_approval", "domains": ["governance"], "conflicts": [],
            "evidence": EVIDENCE, "expires_at": EXPIRES,
        }
        return self.tell(
            who, "reviewer.decision", "reviewer", decision_subject(REVIEW, IDS[who]),
            {**payload, **changes}, outcome=outcome, policy_epoch=self.store.epoch if epoch is None else epoch,
        )

    def notice(self, evidence: str = EVIDENCE[0], status: str = "superseded", **changes: Any) -> Any:
        payload = {"evidence": evidence, "status": status,
                   "replaced_by": digest("f") if status == "superseded" else None}
        return self.tell("coordinator", "reviewer.evidence", "review_coordinator",
                         evidence_subject(evidence), {**payload, **changes})

    def ready(self, **changes: Any) -> "ReviewWorld":
        """One independent reviewer for governance and one open request."""
        self.register.appoint(self.appointment("reviewer"), T0)
        self.register.request(self.request(**changes), T0)
        return self
