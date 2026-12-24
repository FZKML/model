"""A synthetic world with registered sources and signed grants."""

from typing import Any

from fzkml_common import Record
from policy import RightsEngine
from source_support import artifact, subject
from support import digest
from trust_boundary import Principal
from trust_support import LATER, T0, World

READER = "worker:reader"
EXTRA = {
    "rights": Principal("governance:rights", "governance", frozenset({"rights_reviewer"}), "org-d", LATER),
    "reader": Principal(READER, "retrieval", frozenset({"rights_requester"}), "org-w", LATER),
    "rights_two": Principal("governance:rights-two", "governance", frozenset({"rights_reviewer"}), "org-e", LATER),
    "rights_0": Principal("governance:rights-0", "governance", frozenset({"rights_reviewer"}), "org-f", LATER),
    "rights_1": Principal("governance:rights-1", "governance", frozenset({"rights_reviewer"}), "org-f", LATER),
    "kin": Principal("worker:kin", "retrieval", frozenset({"rights_requester"}), "org-d", LATER),
    "other": Principal("worker:other", "retrieval", frozenset({"rights_requester"}), "org-w", LATER),
}


class RightsWorld(World):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        super().__init__(store, ledger)
        for name, principal in EXTRA.items():
            self.authority.enroll(principal, name, name.encode().ljust(32, b"-"), LATER)
        self.engine = RightsEngine(self.store, self.ledger, self.authority)

    def add(self, record: Record) -> Record:
        self.engine.registry.observe(record, origin="https://git.invalid/alpha", audience="public")
        return record

    def source(self, content: bytes = b"synthetic", **options: Any) -> Record:
        return self.add(artifact(content, policy_epoch=self.store.epoch, **options))

    def signed(self, who: str, kind: str, role: str, payload: dict[str, Any], **options: Any) -> Any:
        from fzkml_common import seal
        actor = {"id": EXTRA[who].id, "role": role}
        return self.authority.sign(who, seal(**{
            "kind": kind, "payload": {"schema_version": "1.0.0", **payload}, "actor": actor,
            "policy_epoch": self.store.epoch, "created_at": T0, "purpose": "governance", **options,
        }))

    def grant_statement(
        self, source: Record, name: str = "grant-1", previous: Record | None = None,
        by: str = "rights", **changes: Any,
    ) -> Any:
        payload = source["payload"]
        body = {
            "identity": subject(source), "revision": payload["revision"],
            "artifact_digest": payload["artifact"]["digest"] if payload["artifact"] else None,
            "rights_holder": payload["owner"], "effect": "permit", "status": "active",
            "operations": ["retrieval"], "principals": [READER], "purposes": ["internal_research"],
            "audience": "organization", "conditions": [], "verification": "VERIFIED",
            "proof_digest": digest("f"), "not_before": T0, "expires_at": "2030-06-01T00:00:00Z",
        }
        return self.signed(
            by, "rights.grant", "rights_reviewer", {**body, **changes},
            subject_id=f"rights:grant:{name}", previous=previous,
        )

    def grant(self, source: Record, name: str = "grant-1", now: str = T0, **changes: Any) -> Record:
        return self.engine.record_grant(self.grant_statement(source, name, **changes), now)

    def withdraw(self, source: Record, grant: Record, status: str = "withdrawn", by: str = "rights") -> Record:
        name = grant["envelope"]["subject"]["id"].rsplit(":", 1)[1]
        kept = {k: v for k, v in grant["payload"].items() if k not in ("schema_version", "status")}
        return self.grant(source, name, previous=grant, status=status, by=by, **kept)

    def ask(self, *sources: Record, by: str = "reader", **changes: Any) -> Any:
        body = {
            "operation": "retrieval", "declared_purpose": "internal_research",
            "audience": "organization", "accepted_conditions": [],
            "sources": [
                {"identity": subject(item), "revision": item["payload"]["revision"],
                 "artifact_digest": item["payload"]["artifact"]["digest"]}
                for item in sources
            ],
        }
        return self.signed(
            by, "rights.request", "rights_requester", {**body, **changes},
            subject_id="synthetic:rights-request",
        )
