"""A synthetic world of principals for boundary tests. Keys here are not secrets."""

from typing import Any

from fzkml_common import Ledger, seal
from support import digest
from trust_boundary import Authority, Gate, GovernanceStore, Principal

T0, T1, T2 = "2030-01-01T00:00:00Z", "2030-01-01T00:01:00Z", "2030-01-01T00:05:00Z"
LATER = "2030-12-31T00:00:00Z"
RESOURCE = {"id": "synthetic:artifact:1", "digest": digest("a")}

PRINCIPALS = {
    "issuer": Principal("governance:issuer", "governance", frozenset({"capability_issuer"}), "org-a", LATER),
    "owner": Principal("governance:owner", "governance", frozenset({"policy_owner"}), "org-b", LATER),
    "deputy": Principal("governance:deputy", "governance", frozenset({"policy_owner"}), "org-a", LATER),
    "reviewer": Principal("reviewer:one", "governance", frozenset({"reviewer"}), "org-c", LATER),
    "worker_reviewer": Principal("reviewer:three", "execution", frozenset({"reviewer"}), "org-c", LATER),
    "worker_owner": Principal("governance:insider", "governance", frozenset({"policy_owner"}), "org-w", LATER),
    "same_author": Principal("reviewer:two", "governance", frozenset({"reviewer"}), "org-w", LATER),
    "intake": Principal("worker:intake", "acquisition", frozenset({"capability_holder"}), "org-w", LATER),
    "parser": Principal("worker:parser", "processing", frozenset({"capability_holder"}), "org-w", LATER),
    "agent": Principal("worker:agent", "execution", frozenset({"capability_holder"}), "org-w", LATER),
}


class World:
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        self.store = GovernanceStore(store)
        self.ledger = Ledger(ledger)
        self.authority = Authority(self.store)
        for name, principal in PRINCIPALS.items():
            self.authority.enroll(principal, name, name.encode().ljust(32, b"-"), LATER)
        self.gate = Gate(self.store, self.ledger, self.authority)

    def close(self) -> None:
        self.store.close()
        self.ledger.close()

    def say(self, who: str, kind: str, role: str, payload: dict[str, Any], **changes: Any) -> Any:
        options: dict[str, Any] = {
            "kind": kind, "subject_id": f"synthetic:{kind}", "purpose": "governance",
            "payload": {"schema_version": "1.0.0", **payload},
            "actor": {"id": PRINCIPALS[who].id, "role": role},
            "policy_epoch": self.store.epoch, "created_at": T0,
        }
        return self.authority.sign(who, seal(**{**options, **changes}))

    def capability(self, by: str = "issuer", envelope: dict[str, Any] | None = None, **changes: Any) -> Any:
        payload = {
            "edge": "e02", "action": "parse", "holder": "worker:parser", "resource": RESOURCE,
            "data_class": "internal", "not_before": T0, "expires_at": T2,
        }
        role = "capability_issuer"
        return self.say(by, "trust.capability", role, {**payload, **changes}, **(envelope or {}))

    def request(self, capability: Any, /, by: str = "parser", **changes: Any) -> Any:
        grant = capability["record"]["payload"]
        payload = {
            "capability": capability["record"]["envelope"]["digest"],
            "action": grant["action"], "resource": grant["resource"],
        }
        return self.say(by, "trust.request", "capability_holder", {**payload, **changes})

    def review(
        self, by: str = "reviewer", role: str = "reviewer", outcome: str = "PASS",
        action: str = "acquire", resource: dict[str, str] = RESOURCE, expires_at: str = LATER,
    ) -> Any:
        payload = {"action": action, "resource": resource, "expires_at": expires_at}
        return self.say(by, "trust.review", role, payload, outcome=outcome)
