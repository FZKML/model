"""Rehearse one explicitly opted-in local session on the existing gateway."""

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

from fzkml_common import ContractError, Record, canonical, load, parse_time, reference, sha256, verify

from .adapters import HttpResponse
from .offline import OfflineProvider, ScriptedTransport
from .provider import Call, Identity, Reply
from .streamed import read_stream

LOCAL_SESSION = "inference.local_session"
_TOOLS = {
    "analyze_federated_round": (("record_digest", "string", 71),),
    "check_verifier_record": (("record_digest", "string", 71),),
    "exact_add": (("left", "integer", 1048576), ("right", "integer", 1048576)),
    "inspect_engineering_evidence": (("record_digest", "string", 71),),
    "inspect_rust_os_source": (("source_digest", "string", 71),),
}


def tool_profiles() -> list[dict[str, Any]]:
    """Closed proposal shapes. A signed profile selects which of them to offer."""
    return [
        {"name": name, "arguments": [
            {"name": argument, "type": kind, "required": True, "maximum": maximum}
            for argument, kind, maximum in arguments
        ]}
        for name, arguments in sorted(_TOOLS.items())
    ]


@dataclass(frozen=True)
class LocalObservation:
    """Identity and capacity reported by the recorded synthetic startup."""

    host: str
    runtime: str
    artifact: str
    available_bytes: int | None
    required_bytes: int | None


def identity_digest(identity: Identity) -> str:
    return sha256(canonical(asdict(identity)))


class LocalServing(OfflineProvider):
    """A session with fixed count and completion wire formats, backed by in-memory responses."""

    def __init__(
        self, binding: Record, identity: Identity, observation: LocalObservation,
        transport: ScriptedTransport, *, enable_synthetic: bool = False, streaming: bool = False,
    ) -> None:
        if enable_synthetic is not True or type(streaming) is not bool:
            raise ContractError("execution_disabled")
        if (
            identity.route != "local" or identity.backend not in ("llama_cpp", "vllm")
            or None in (identity.build_digest, identity.tokenizer_digest, identity.template_digest)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*(?:/[a-zA-Z0-9][a-zA-Z0-9_.-]*)?", identity.served_name)
        ):
            raise ContractError("identity_mismatch")
        try:
            endpoint = urlsplit(identity.destination)
            loopback = endpoint.hostname in ("127.0.0.1", "::1") and endpoint.port is not None
        except ValueError:
            raise ContractError("unexpected_destination") from None
        if not loopback or endpoint.scheme != "http" or any(
            (endpoint.username, endpoint.password, endpoint.path, endpoint.query, endpoint.fragment)
        ):
            raise ContractError("unexpected_destination")
        super().__init__(identity, transport)
        self._streaming = streaming
        self._startup_transport = transport
        self._startup_adapter = self.adapter
        self._transport()
        self._binding = load(canonical(binding))
        envelope = self._binding["envelope"]
        if envelope["kind"] != LOCAL_SESSION:
            raise ContractError("wrong_record_kind")
        if envelope["decision"]["outcome"] != "NO_DECISION":
            raise ContractError("execution_disabled")
        pins = self._binding["payload"]
        if (
            pins["identity"] != identity_digest(identity)
            or (pins["host"], pins["runtime"], pins["artifact"]) != (observation.host, observation.runtime, observation.artifact)
        ):
            raise ContractError("identity_mismatch")
        available, required = observation.available_bytes, observation.required_bytes
        if type(available) is not int or available < 0 or type(required) is not int or required < 1:
            raise ContractError("capacity_unassessed")
        if required > min(available, pins["memory_limit_bytes"]):
            raise ContractError("capacity_exceeded")

    def describe(self) -> Identity:
        if self.adapter is not self._startup_adapter or identity_digest(self.identity) != self._binding["payload"]["identity"]:
            raise ContractError("identity_mismatch")
        return super().describe()

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        if not self._streaming:
            return super().complete(call, step)
        identity = self._checked_call(call)
        body = self._send(self._adapter.completion(call, streaming=True), step)
        return read_stream(self._adapter, body, identity, step)

    def _transport(self) -> ScriptedTransport:
        if self.transport is not self._startup_transport or any(type(item) is not HttpResponse for item in self.transport.script):
            raise ContractError("network_disabled")
        return super()._transport()

    def bind(self, request: Record, profile: Record, decision: Record) -> dict[str, str]:
        """Check exact request, approved profile and broker decision before any provider call."""
        verify(decision)
        pins = self._binding["payload"]
        for name, record in (("request", request), ("profile", profile), ("decision", decision)):
            if pins[name] != record["envelope"]["digest"]:
                raise ContractError("resource_mismatch")
        if request["envelope"]["purpose"] != "synthetic_test" or request["payload"]["data_class"] != "public":
            raise ContractError("data_class_exceeded")
        catalog = {tool["name"]: tool for tool in tool_profiles()}
        if any(catalog.get(tool["name"]) != tool for tool in profile["payload"]["tools"]):
            raise ContractError("tool_not_allowed")
        return reference("local_session", self._binding)

    def require_current(self, now: str, epoch: int, revoked: Callable[[str], bool]) -> None:
        envelope, pins = self._binding["envelope"], self._binding["payload"]
        if epoch != envelope["policy_epoch"]:
            raise ContractError("stale_policy_epoch")
        if not parse_time(envelope["created_at"]) <= parse_time(now) < parse_time(pins["expires_at"]):
            raise ContractError("time_exceeded")
        if any(revoked(value) for value in (envelope["digest"], *(pins[key] for key in ("profile", "decision", "host", "runtime", "artifact")))):
            raise ContractError("revoked")

    @staticmethod
    def check_proposal(arguments: dict[str, Any]) -> None:
        """A reference is an exact digest, never a path or a fetch instruction."""
        for key in ("record_digest", "source_digest"):
            if key in arguments and not re.fullmatch(r"sha256:[0-9a-f]{64}", arguments[key]):
                raise ContractError("invalid_tool_arguments")
