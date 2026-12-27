"""Synthetic agents, proposals and leases."""

from typing import Any

from broker import Broker, Decision
from fzkml_common import Record, seal
from rights_support import RightsWorld
from support import digest
from trust_boundary import Principal
from trust_support import LATER, T0, T1

REPOSITORY = "git.invalid/alpha/core"
BASE, NEXT = "a" * 40, "b" * 40
SOON = "2030-01-01T00:20:00Z"
AGENTS = {
    "writer": Principal("agent:writer", "execution", frozenset({"capability_holder", "specialist"}), "org-w", LATER),
    "second": Principal("agent:second", "execution", frozenset({"capability_holder", "specialist"}), "org-w", LATER),
    "critic": Principal("agent:critic", "execution", frozenset({"capability_holder", "review_agent"}), "org-c", LATER),
    "own_critic": Principal("agent:own-critic", "execution", frozenset({"capability_holder", "review_agent"}), "org-w", LATER),
    "scorer": Principal("agent:scorer", "execution", frozenset({"capability_holder", "evaluation_agent"}), "org-e", LATER),
    "both": Principal("agent:both", "execution", frozenset({"capability_holder", "specialist", "review_agent"}), "org-w", LATER),
    "security": Principal("governance:security", "governance", frozenset({"security_owner"}), "org-s", LATER),
}
LIMITS = {
    "actions": 5, "cpu_seconds": 600, "tokens": 10000, "output_bytes": 1 << 20, "cost_microunits": 1000,
}
NOTHING = dict.fromkeys(LIMITS, 0)


def ceiling(**amounts: int) -> dict[str, int]:
    return {**NOTHING, "actions": 1, **amounts}


class BrokerWorld(RightsWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        super().__init__(store, ledger)
        for name, principal in AGENTS.items():
            self.authority.enroll(principal, name, name.encode().ljust(32, b"-"), LATER)
        self.heads: dict[str, str] = {REPOSITORY: BASE}
        self.broker = Broker(self.gate, self.heads.get)
        self.serial = 0

    def nonce(self) -> str:
        self.serial += 1
        return f"{self.serial:032x}"

    def speak(self, who: str, kind: str, payload: dict[str, Any], role: str = "capability_holder", **more: Any) -> Any:
        return self.authority.sign(who, seal(**{
            "kind": kind, "subject_id": f"synthetic:{kind}", "purpose": "governance",
            "payload": {"schema_version": "1.0.0", **payload},
            "actor": {"id": self.authority.key_owner(who).id, "role": role},
            "policy_epoch": self.store.epoch, "created_at": T0, **more,
        }))

    def proposal(self, who: str = "writer", *, write: bool = False, **changes: Any) -> Record:
        """Read-only unless a test asks for more, like the contract itself."""
        roles = AGENTS[who].roles - {"capability_holder"}
        payload = {
            "schema_version": "1.0.0", "task": "synthetic:task:1", "agent": AGENTS[who].id,
            "role": max(roles), "repository": REPOSITORY, "base_sha": BASE,
            "mode": "write" if write else "read", "paths": ["src/broker"],
            "operations": ["read_files", "propose_patch"] if write else ["read_files"],
            "worker_profile": None, "budget": LIMITS, "parent": None, "nonce": self.nonce(),
            "expires_at": SOON, **changes,
        }
        return seal(
            kind="task.proposal", subject_id="synthetic:proposal", payload=payload, purpose="governance",
            actor={"id": AGENTS[who].id, "role": "capability_holder"}, policy_epoch=self.store.epoch,
            created_at=T0,
        )

    def crossing(self, who: str, proposal: Record, **changes: Any) -> tuple[Any, Any]:
        """The holder's request and the governance capability for one exact proposal."""
        resource = {"id": proposal["payload"]["task"], "digest": proposal["envelope"]["digest"]}
        capability = self.capability(**{
            "edge": "e05", "action": "run_task", "holder": AGENTS[who].id, "resource": resource, **changes,
        })
        request = self.speak(who, "trust.request", {
            "capability": capability["record"]["envelope"]["digest"], "action": "run_task", "resource": resource,
        })
        return request, capability

    def acquire(self, who: str = "writer", now: str = T1, **changes: Any) -> Decision:
        proposal = self.proposal(who, **changes)
        return self.broker.acquire(proposal, *self.crossing(who, proposal), now)

    def lease(self, who: str = "writer", now: str = T1, **changes: Any) -> str:
        decision = self.acquire(who, now, **changes)
        if decision.lease is None:
            raise AssertionError(decision.reason)
        return str(decision.lease["envelope"]["subject"]["id"])

    def act(self, lease: str, who: str = "writer", now: str = T1, **changes: Any) -> Decision:
        return self.broker.authorize(self.action(lease, who, **changes), now)

    def action(self, lease: str, who: str = "writer", **changes: Any) -> Any:
        return self.speak(who, "task.action", {
            "lease": lease, "operation": "read_files", "paths": ["src/broker/broker.py"], "subject": None,
            "ceiling": ceiling(), "nonce": self.nonce(), **changes,
        })

    def patch(self, lease: str, who: str = "writer", now: str = T1, **changes: Any) -> Decision:
        return self.act(lease, who, now, **{"operation": "propose_patch", "subject": digest("d"), **changes})

    def start(self, lease: str, who: str = "writer", now: str = T1, **changes: Any) -> str:
        """Have a write allowed and picked up by a tracked executor. Returns the decision it works on."""
        receipt = self.patch(lease, who, now, **changes).receipt
        subject = receipt["payload"]["subject"]
        return self.broker.redeem(
            receipt, operation="propose_patch", subject=subject, now=now, tracked=True
        ).decision

    def end(self, lease: str, who: str = "security", action: str = "cancel", now: str = T1, **more: Any) -> Record:
        role = "capability_holder" if who in AGENTS and who != "security" else "security_owner"
        return self.broker.order(self.speak(who, "task.order", {"lease": lease, "action": action}, role, **more), now)
