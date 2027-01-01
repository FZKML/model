"""Synthetic plans and a headless single-checkpoint gateway for #256."""

from collections.abc import Iterator, Mapping
from dataclasses import replace

from fzkml_common import Record, sha256, seal
from gateway import Message
from gateway.__main__ import fresh
from gateway.messages import messages_digest
from routing.unified import Allowance, Budget, Generation, Scope, Stage, ToolObservation, compile_plan, generation_budget, nonce, trace
from trust_boundary.labels import Label

DOMAINS = {
    "software_engineering": "test_evidence", "rust": "rust_inventory", "python": "python_inventory",
    "defensive_security": "policy_evidence", "cryptographic_api": "api_compatibility",
    "zero_knowledge": "verification_evidence", "secure_aggregation": "aggregation_accounting",
    "federated_learning": "round_accounting", "mathematics": "exact_arithmetic", "os": "boot_evidence",
}
CAP = Allowance(100, 24, 0)
BUDGET = Budget(input_tokens=200, output_tokens=48, cost_microunits=0, generations=2)
EXPIRES = "2030-01-01T00:08:00Z"


def digest(text: str) -> str:
    return sha256(text.encode())


def cases() -> Iterator[tuple[str, tuple[Stage, ...]]]:
    kinds = tuple(DOMAINS)
    for number in range(24):
        left = kinds[number % len(kinds)]
        right = kinds[(number + 1 + number // len(kinds)) % len(kinds)]
        evidence = digest(f"synthetic-work:{number}:{left}"), digest(f"synthetic-work:{number}:{right}")
        yield f"mixed-{number:02d}", (
            Stage("left", left, (), (), (evidence[0],), tool=DOMAINS[left]),
            Stage("right", right, (), (), (evidence[1],), tool=DOMAINS[right]),
            Stage("combine", left, ("left", "right"), (), evidence, allowance=CAP),
            Stage("review", right, ("combine",), (), evidence, allowance=CAP),
        )


class Lab:
    def __init__(self) -> None:
        self.desk = fresh()
        self.profile = self.desk.profile()
        self.manifest = self.desk.model[0]

    def close(self) -> None:
        self.desk.store.close()
        self.desk.ledger.close()

    def plan(self, case: str, stages: tuple[Stage, ...], **options) -> Record:
        scope = Scope(self.desk.caller, "engineering", self.desk.lease, EXPIRES, (),
                      tuple(sorted({item for stage in stages for item in stage.evidence})), tuple(sorted(DOMAINS.values())))
        return compile_plan(self.profile["record"], self.manifest, options.pop("scope", scope), stages,
                            options.pop("budget", BUDGET), name=case, created_at=self.desk.now, seed=7,
                            policy_epoch=self.desk.ledger.epoch, **options)

    def permit(self, scope: Mapping, stage: Mapping, now: str) -> bool:
        return (scope["principal"] == self.desk.caller and scope["lease"] == self.desk.lease
                and scope["purpose"] == "engineering" and not self.desk.store.stopped and now < scope["expires_at"])

    def trace(self, plan: Record, arm: str, observations=None, **options) -> Record:
        return trace(plan, self.profile["record"], self.manifest, observations or {}, arm=arm,
                     now=options.pop("now", self.desk.now), policy_epoch=options.pop("policy_epoch", self.desk.ledger.epoch),
                     permit=options.pop("permit", self.permit), receipts=self.desk.ledger, **options)

    def tool_results(self, stages: tuple[Stage, ...]) -> dict[str, ToolObservation | Generation]:
        return {stage.id: ToolObservation(stage.tool, digest(stage.id + stage.evidence[0]), stage.evidence)
                for stage in stages if stage.tool is not None}

    def request(self, plan: Record, stage: Stage) -> tuple[Record, tuple[Message, ...]]:
        text = f"Synthetic conformance summary for {stage.domain}"
        messages = (Message("user", text, Label("public", trusted=False)),)
        wanted = {"schema_version": "1.0.0", "profile": plan["payload"]["model"]["profile"],
                  "messages_digest": messages_digest(messages), "messages": 1, "data_class": "public", "sources": [],
                  "tools": [], "response": None, "max_output_tokens": CAP.output_tokens, "sampling": {
                      "temperature_milli": 0, "seed": plan["payload"]["seed"],
                  }, "redaction": None, "nonce": nonce(plan, stage.id)}
        return seal(kind="inference.request", subject_id=f"inference:request:{wanted['nonce']}", payload=wanted,
                    purpose="rag", actor={"id": self.desk.caller, "role": "capability_holder"},
                    policy_epoch=self.desk.ledger.epoch, created_at=self.desk.now), messages

    def generate(self, plan: Record, stage: Stage, observations: Mapping[str, ToolObservation | Generation]) -> Generation:
        request, messages = self.request(plan, stage)
        now = self.desk.now
        budget = generation_budget(plan, self.profile["record"], self.manifest, stage.id, request, observations,
                                   now=now, policy_epoch=self.desk.ledger.epoch, permit=self.permit, receipts=self.desk.ledger)
        needed = {"actions": 1, "cpu_seconds": 0, "output_bytes": 4096, **budget}
        allowed = self.desk.broker.authorize(self.desk._ask("task.action", {
            "lease": self.desk.lease, "operation": "request_inference", "paths": [], "ceiling": needed,
            "subject": request["envelope"]["digest"], "nonce": self.desk._nonce(),
        }), now).receipt
        self.desk.provider.script[:] = ["Synthetic checked evidence summary"]
        result = self.desk.gateway.infer(request, messages, profile=self.profile, decision=allowed, model=self.desk.model)
        return Generation(request, result.record, stage.evidence)


def replace_stage(stages: tuple[Stage, ...], name: str, **changes) -> tuple[Stage, ...]:
    return tuple(replace(stage, **changes) if stage.id == name else stage for stage in stages)
