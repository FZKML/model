"""A synthetic qualified model behind a mock provider."""

from collections.abc import Callable
from typing import Any

from broker_support import AGENTS, BrokerWorld, ceiling
from fzkml_common import Record, canonical, seal, sha256
from gateway import Export, Gateway, Identity, Message, Result, messages_digest
from gateway.mock import MockProvider
from model_manifest import build_digest
from model_support import ModelWorld, ref
from source_support import subject
from support import digest
from trust_boundary import Principal
from trust_boundary.labels import Label
from trust_support import LATER, T0, T1

PUBLIC = Label("public", trusted=True)
FOUND = Label("public", trusted=False)
SECRET = "PRIVATE-PROMPT-MARKER"
LOOKUP = {"name": "lookup", "arguments": [
    {"name": "limit", "type": "integer", "required": False, "maximum": 50},
    {"name": "query", "type": "string", "required": True, "maximum": 40},
]}
DELETE = {"name": "delete", "arguments": []}
ANSWER = [
    {"name": "ok", "type": "boolean", "required": True, "maximum": None},
    {"name": "why", "type": "string", "required": False, "maximum": 20},
]
ASKER = "agent:asker"
# An agent that may also ask for rights, enrolled by every world like the others.
AGENTS["asker"] = Principal(
    ASKER, "execution", frozenset({"capability_holder", "specialist", "rights_requester"}), "org-w", LATER,
)


def verify_model_once(world: "GatewayWorld") -> None:
    """For many calls to one unchanged model. The first check is the real one, and takes most of a call's time.

    Only where neither the model nor its records change. ``test_gateway`` checks the model at every call.
    """
    real, seen = world.verifier.qualified, set()

    def qualified(record: Any, attestation: Any, qualification: Any, now: str) -> None:
        key = (sha256(canonical([record, attestation, qualification])), world.store.epoch, now)
        if key not in seen:
            real(record, attestation, qualification, now)
            seen.add(key)

    world.verifier.qualified = qualified  # type: ignore[method-assign]


class GatewayWorld(ModelWorld, BrokerWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:") -> None:
        super().__init__(store, ledger)
        payload = self.payload()
        self.model = self.manifest(payload)
        evaluation = next(self.records[item["dataset"]["digest"]] for item in payload["datasets"] if item["use"] == "evaluation")
        self.proof = (self.model, self.attest(self.model), self.qualify(self.model, evaluation))
        self.now = T1
        self.ticks: list[Any] = []
        self.identity = Identity(
            "local", "local:mock", "mock", "1.0.0", "synthetic/tiny", build_digest(payload),
            payload["compatibility"]["tokenizer_digest"], digest("7"), 64,
        )
        self.renew()

    def renew(self, actions: int = 50) -> None:
        """Another lease, for example after a provider went over the ceiling of the last one."""
        self.name = self.lease("writer", operations=["request_inference"], budget={
            "actions": actions, "cpu_seconds": 0, "tokens": 2000 * actions, "output_bytes": 1 << 20, "cost_microunits": 1000000,
        })

    def clock(self) -> str:
        """The fixed time, unless a test queued something to happen at this reading."""
        if self.ticks:
            event = self.ticks.pop(0)
            if isinstance(event, str):
                self.now = event
            else:
                event()
        return self.now

    def profile(self, by: str = "owner", role: str = "policy_owner", envelope: dict[str, Any] | None = None,
                **changes: Any) -> Any:
        identity = {name: getattr(self.identity, name) for name in Identity.__dataclass_fields__}
        manifest = ref(self.model) if self.identity.route == "local" else None
        return self.say(by, "inference.profile", role, {
            **identity, "manifest": manifest, "max_data_class": "internal",
            "max_output_tokens": 16, "timeout_seconds": 60,
            "price": {"input_microunits_per_kilotoken": 1500, "output_microunits_per_kilotoken": 3000},
            "tools": [DELETE, LOOKUP], "expires_at": LATER, **changes,
        }, **(envelope or {}))

    def host(self) -> None:
        """Turn the mock into a stand-in for an approved outside service."""
        self.identity = Identity(
            "hosted", "https://inference.invalid/v1", "mock", "1.0.0", "outside/large", None, None, None, 64,
        )

    def ask_model(self, profile: Any, messages: tuple[Message, ...], **changes: Any) -> Record:
        classes = [item.label.data_class for item in messages]
        return seal(
            kind="inference.request", subject_id="synthetic:inference:1", purpose="synthetic_test",
            actor={"id": AGENTS["writer"].id, "role": "capability_holder"}, policy_epoch=self.store.epoch,
            created_at=T0, payload={
                "schema_version": "1.0.0", "profile": ref(profile["record"]),
                "messages_digest": messages_digest(messages), "messages": len(messages),
                "data_class": "internal" if "internal" in classes else "public",
                "sources": sorted({item.source for item in messages if item.source}), "tools": [],
                "response": None, "max_output_tokens": 16,
                "sampling": {"temperature_milli": 0, "seed": 7}, "redaction": None,
                "nonce": self.nonce(), **changes,
            },
        )

    def permit(self, request: Record, who: str = "writer", **limits: int) -> Record:
        most = ceiling(**{"tokens": 1000, "output_bytes": 4096, "cost_microunits": 5000, **limits})
        decision = self.act(
            self.name, who, operation="request_inference", paths=[], subject=request["envelope"]["digest"],
            ceiling=most,
        )
        assert decision.allowed, decision.reason
        return decision.receipt

    def gateway(self, *script: Any, provider: Any = None, **options: Any) -> Gateway:
        self.provider = provider or MockProvider(self.identity, script)
        found = Gateway(self.broker, self.gate, self.verifier, self.provider, self.clock, **options)
        # A check between two steps would read the clock once more, and events here are queued by reading.
        # On a slow machine that would move them to another stage.
        found.poll_seconds, found.grace_seconds = 60, 10
        return found

    def run(self, *script: Any, messages: tuple[Message, ...] = (Message("user", SECRET + " hello", PUBLIC),),
            profile: Any = None, provider: Any = None, offline: bool = True, limits: dict[str, int] | None = None,
            model: Any = "default", who: str = "writer", rights: Any = None, export: Any = None, **changes: Any) -> Result:
        profile = profile or self.profile()
        request = self.ask_model(profile, messages, **changes)
        gateway = self.gateway(*script, provider=provider, offline=offline)
        return gateway.infer(
            request, messages, profile=profile, decision=self.permit(request, who, **(limits or {})),
            model=self.proof if model == "default" else model, rights=rights,
            export=export(request) if callable(export) else export,
        )

    # Hosted

    def export(self, request: Record, who: str = "writer", reviewer: str = "reviewer", **changes: Any) -> Export:
        resource = {"id": request["envelope"]["subject"]["id"], "digest": request["envelope"]["digest"]}
        capability = self.capability(**{
            "edge": "e08", "action": "external_inference", "resource": resource, "data_class": "public",
            "holder": self.authority.key_owner(who).id, **changes,
        })
        crossing = self.speak(who, "trust.request", {
            "capability": capability["record"]["envelope"]["digest"], "action": "external_inference",
            "resource": resource,
        })
        review = self.review(reviewer, action="external_inference", resource=resource)
        return Export(crossing, capability, review)

    def sourced(self, operation: str) -> tuple[Message, Any, dict[str, Record]]:
        """A message from a registered source, and the asker's right to use it."""
        source = self.source(b"synthetic page")
        grant = self.grant(source, operations=[operation], principals=[ASKER], audience="public" if operation == "external_inference" else "organization")
        statement = self.speak("asker", "rights.request", {
            "operation": operation, "declared_purpose": "internal_research",
            "audience": "organization", "accepted_conditions": [],
            "sources": [{
                "identity": subject(source), "revision": source["payload"]["revision"],
                "artifact_digest": source["payload"]["artifact"]["digest"],
            }],
        }, "rights_requester")
        decision = self.engine.decide(statement, T1)
        assert decision["payload"]["allowed"], decision["payload"]["reason"]
        return Message("user", "found text", FOUND, subject(source)), (source, grant), {subject(source): decision}

    def as_asker(self) -> None:
        payload = {"operations": ["request_inference"], "role": "specialist", "budget": {
            "actions": 20, "cpu_seconds": 0, "tokens": 100000, "output_bytes": 1 << 20, "cost_microunits": 1000000}}
        self.name = self.lease("asker", **payload)
