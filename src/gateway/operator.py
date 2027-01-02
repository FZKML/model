"""Run an explicitly requested operator rehearsal against the built-in synthetic host."""

from dataclasses import replace
from typing import Any

from fzkml_common import ContractError, canonical, seal, sha256
from model_manifest import weights_digest
from trust_boundary.labels import Label

from .adapters import HttpResponse
from .desk import Desk
from .gateway import REQUEST, Gateway
from .local_serving import LOCAL_SESSION, LocalObservation, LocalServing, identity_digest
from .messages import Message, messages_digest
from .offline import ScriptedTransport

BACKENDS = ("vllm", "llama_cpp")
_DESTINATION = "http://127.0.0.1:8080"


def rehearse(desk: Desk, backend: str, *, enabled: bool = False) -> dict[str, Any]:
    """Exercise a single authorized attempt without paths, sockets, model files or free-text inputs."""
    if enabled is not True:
        raise ContractError("execution_disabled")
    if backend not in BACKENDS:
        raise ContractError("runtime_unassessed")

    identity = replace(desk.identity, backend=backend, destination=_DESTINATION)
    desk.identity = identity  # The existing synthetic policy owner signs this exact profile.
    signed = desk.profile(max_data_class="public", max_output_tokens=16)
    profile = signed["record"]["envelope"]
    messages = (Message("user", "Synthetic operator rehearsal.", Label("public")),)
    request = seal(
        kind=REQUEST, subject_id="synthetic:inference:operator", purpose="synthetic_test",
        actor={"id": desk.caller, "role": "capability_holder"}, created_at=desk.now,
        policy_epoch=desk.store.epoch, payload={
            "schema_version": "1.0.0", "profile": {"id": profile["subject"]["id"], "digest": profile["digest"]},
            "messages_digest": messages_digest(messages), "messages": 1, "data_class": "public",
            "sources": [], "tools": [], "response": None, "max_output_tokens": 16,
            "sampling": {"temperature_milli": 0, "seed": 1}, "redaction": None, "nonce": "0" * 32,
        },
    )
    decision = desk.infer(request, desk.now)
    manifest = desk.model[0]["payload"]
    runtime = next(part["artifact_digest"] for part in manifest["components"] if part["role"] == "runtime")
    startup = LocalObservation(sha256(b"synthetic:operator-host"), runtime, weights_digest(manifest), 8192, 4096)
    binding = seal(
        kind=LOCAL_SESSION, subject_id="synthetic:local:operator", purpose="synthetic_test",
        actor={"id": "producer:operator", "role": "producer"}, policy_epoch=desk.store.epoch,
        created_at=desk.now, outcome="NO_DECISION", payload={
            "schema_version": "1.0.0", "synthetic": True, "authorizes_run": False,
            "profile": profile["digest"], "request": request["envelope"]["digest"],
            "decision": decision["envelope"]["digest"], "identity": identity_digest(identity),
            "host": startup.host, "runtime": startup.runtime, "artifact": startup.artifact,
            "memory_limit_bytes": 4096, "expires_at": signed["record"]["payload"]["expires_at"],
        },
    )
    count_field = "count" if backend == "vllm" else "input_tokens"
    transport = ScriptedTransport((
        HttpResponse(200, identity.destination, canonical({count_field: 3})),
        HttpResponse(200, identity.destination, canonical({
            "model": identity.served_name,
            "choices": [{"message": {"content": "Synthetic completion."}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        })),
    ))
    provider = LocalServing(binding, identity, startup, transport, enable_synthetic=True)
    gateway = Gateway(desk.broker, desk.gateway.gate, desk.gateway.verifier, provider, lambda: desk.now)
    result = gateway.infer(request, messages, profile=signed, decision=decision, model=desk.model)
    return {
        "backend": backend, "synthetic": True, "authorizes_run": False,
        "state": result.state, "reason": result.reason, "identity": identity_digest(identity),
        "binding": binding["envelope"]["digest"], "receipt": result.record["envelope"]["digest"],
        "attempt": result.attempt["envelope"]["digest"] if result.attempt else None,
        "usage": result.record["payload"]["usage"], "requests_sent": len(transport.sent),
        "independent_acceptance": "NOT_OBTAINED",
    }
