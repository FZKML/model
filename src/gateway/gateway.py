"""Decide one inference call, make it at most once, and check what came back.

Only mock providers are accepted. A real one needs authorization and a change to this file.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from broker import Broker
from fzkml_common import ContractError, Record, parse_time, reference, seal, sha256, verify
from fzkml_common.ledger import refuse_nested
from model_manifest import Verifier, build_digest, tokenizer_digest
from trust_boundary import Gate
from trust_boundary.labels import CLASSES, Label

from .messages import Message, check_messages, messages_digest
from .provider import Call, Identity, Provider, Reply
from .shapes import check_fields, read

PROFILE, REQUEST, RECEIPT = (f"inference.{name}" for name in ("profile", "request", "receipt"))
# Codes a provider may report itself. Anything else it raises becomes provider_failed.
_PROVIDER_CODES = {
    "malformed_reply", "network_disabled", "redirect_refused", "reply_too_large",
    "structured_output_unsupported", "token_count_unavailable", "tokenizer_mismatch", "unexpected_destination",
}
_CANCELLED = {
    "lease_ended", "lease_expired", "revoked", "stale_policy_epoch", "stopped", "stale_restore",
    "time_exceeded",
}
_MOST_TOKENS = 1 << 31
_CALL_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


@dataclass(frozen=True)
class Export:
    """What a hosted call needs on top of a lease."""

    crossing: Any
    capability: Any
    review: Any


@dataclass(frozen=True)
class ToolProposal:
    """A tool the model asked for. Nobody has agreed to run it."""

    id: str = field(repr=False)
    name: str
    arguments: Mapping[str, Any] = field(repr=False)


@dataclass(frozen=True)
class Result:
    record: Record
    text: str | None = field(default=None, repr=False)
    value: Mapping[str, Any] | None = field(default=None, repr=False)
    tools: tuple[ToolProposal, ...] = ()
    label: Label = Label()
    """Generated text is never trusted, and is at least as sensitive as the prompt."""

    @property
    def state(self) -> str:
        return str(self.record["payload"]["state"])

    @property
    def reason(self) -> str:
        return str(self.record["payload"]["reason"])


class Gateway:
    def __init__(
        self, broker: Broker, gate: Gate, verifier: Verifier, provider: Provider,
        clock: Callable[[], str], *, offline: bool = True,
    ) -> None:
        if provider.boundary != "mock":
            raise ContractError("execution_disabled")
        # One stop, one revocation list and one epoch for every check below.
        if not broker.store is gate.store is verifier.authority.store is verifier.engine.store:
            raise ContractError("different_store")
        self.broker = broker
        self.gate = gate
        self.verifier = verifier
        self.provider = provider
        self.clock = clock
        self.offline = offline
        self.ledger = broker.ledger

    def infer(
        self, request: Record, messages: Sequence[Message], *, profile: Any, decision: Record,
        model: tuple[Record, Any, Any] | None = None,
        rights: Mapping[str, Record] | None = None, export: Export | None = None,
    ) -> Result:
        """Run ``request`` on the one provider here, or say why not.

        ``decision`` is the broker's receipt for this exact request. ``model`` is the manifest,
        attestation and qualification of a local build. ``rights`` holds a decision per source.
        """
        self.broker.store.refuse_nested()
        refuse_nested(self.ledger.db)
        facts: dict[str, Any] = {
            "request": None, "profile": None, "build_digest": None, "lease": None, "route": None,
            "backend": None, "provider_called": False, "usage": None, "response_digest": None,
            "tool_calls": 0,
        }
        inputs: list[dict[str, str]] = []
        messages = tuple(messages)
        result: dict[str, Any] = {}
        started = False
        try:
            now = self.clock()
            parse_time(now)
            wanted, allowed = self._documents(request, profile, facts, inputs, now)
            label = self._content(wanted, allowed, messages)
            identity = self._model(allowed, model, facts, now)
            if self._ask(self.provider.describe) != identity:
                raise ContractError("identity_mismatch")
            if allowed["route"] == "hosted":
                self._exportable(wanted, export)
            digest = request["envelope"]["digest"]
            grant = self.broker.redeem(
                decision, operation="request_inference", subject=digest, now=now
            )
            facts["lease"] = grant.lease_id
            agent = grant.lease["agent"]
            self._rights(wanted, allowed, rights or {}, agent, now)
            if export is not None:
                self._cross(request, export, agent, now)
            # Counting already shows the prompt to the provider, so every permission comes first.
            offered = [tool for tool in allowed["tools"] if tool["name"] in wanted["tools"]]
            call = Call(
                allowed["served_name"], messages, tuple(deepcopy(offered)),
                deepcopy(wanted["response"]), wanted["max_output_tokens"], **wanted["sampling"],
            )
            step, ended = self._watch(grant.lease_id, allowed, now)
            step()
            facts["provider_called"] = True
            counted = self._count(call)
            if counted + wanted["max_output_tokens"] > allowed["context_tokens"]:
                raise ContractError("context_exceeded")
            most = _cost(allowed["price"], counted, wanted["max_output_tokens"])
            if (
                counted + wanted["max_output_tokens"] > grant.ceiling["tokens"]
                or most > grant.ceiling["cost_microunits"]
            ):
                raise ContractError("budget_exceeded")
            step()
            started = True
            reply = self._call(call, step, ended)
            result = self._accept(reply, identity, wanted, offered, counted, grant.ceiling, allowed, facts)
            result["label"] = Label(label.data_class, trusted=False)
            state, reason = "COMPLETED", "reply_accepted"
        except ContractError as error:
            reason, result = error.code, {}
            state = "REFUSED"
            if started:
                state = "CANCELLED" if reason in _CANCELLED else "FAILED"
        return Result(self._record(state, reason, facts, inputs), **result)

    # Before the call

    def _documents(
        self, request: Record, profile: Any, facts: dict[str, Any], inputs: list[dict[str, str]],
        now: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        verify(request)
        if request["envelope"]["kind"] != REQUEST:
            raise ContractError("wrong_record_kind")
        owner = self.broker.authority.verify(profile, kind=PROFILE, role="policy_owner", now=now)
        if owner.plane != "governance":
            raise ContractError("issuer_outside_governance")
        record = profile["record"]
        envelope, wanted, allowed = record["envelope"], request["payload"], record["payload"]
        if wanted["profile"] != {"id": envelope["subject"]["id"], "digest": envelope["digest"]}:
            raise ContractError("profile_mismatch")
        if envelope["policy_epoch"] != self.broker.store.epoch:
            raise ContractError("stale_policy_epoch")
        if self.broker.store.is_revoked(envelope["digest"]):
            raise ContractError("revoked")
        if envelope["decision"]["outcome"] in ("DENY", "FAIL", "NO_DECISION"):
            raise ContractError("profile_negative")
        if now >= allowed["expires_at"]:
            raise ContractError("profile_expired")
        facts.update(
            request=request["envelope"]["digest"], profile=envelope["digest"],
            route=allowed["route"], backend=allowed["backend"],
        )
        inputs += [reference("profile", record), reference("request", request)]
        if (allowed["backend"] == "hosted") > (allowed["route"] == "hosted"):
            raise ContractError("unexpected_route")
        for tool in allowed["tools"]:
            check_fields(tool["arguments"])
        if wanted["response"] is not None:
            check_fields(wanted["response"])
        names = [tool["name"] for tool in allowed["tools"]]
        if len(set(names)) != len(names):
            raise ContractError("duplicate_tool")
        if not set(wanted["tools"]) <= set(names):
            raise ContractError("tool_not_allowed")
        if wanted["max_output_tokens"] > allowed["max_output_tokens"]:
            raise ContractError("budget_exceeded")
        return wanted, allowed

    def _content(
        self, wanted: dict[str, Any], allowed: dict[str, Any], messages: tuple[Message, ...]
    ) -> Label:
        if len(messages) != wanted["messages"] or messages_digest(messages) != wanted["messages_digest"]:
            raise ContractError("content_mismatch")
        label = check_messages(messages)
        if label.data_class != wanted["data_class"]:
            raise ContractError("data_class_mismatch")
        if CLASSES.index(label.data_class) > CLASSES.index(allowed["max_data_class"]):
            raise ContractError("data_class_exceeded")
        if {item.source for item in messages if item.source is not None} != set(wanted["sources"]):
            raise ContractError("source_mismatch")
        return label

    def _model(
        self, allowed: dict[str, Any], model: tuple[Record, Any, Any] | None,
        facts: dict[str, Any], now: str,
    ) -> Identity:
        """The identity this profile promises, after checking the build behind it."""
        if allowed["route"] == "local":
            if model is None:
                raise ContractError("model_not_qualified")
            manifest, attestation, qualification = model
            self.verifier.qualified(manifest, attestation, qualification, now)
            envelope = manifest["envelope"]
            if (
                allowed["manifest"] != {"id": envelope["subject"]["id"], "digest": envelope["digest"]}
                or allowed["build_digest"] != build_digest(manifest["payload"])
            ):
                raise ContractError("model_mismatch")
            if allowed["tokenizer_digest"] != tokenizer_digest(manifest["payload"]):
                raise ContractError("tokenizer_mismatch")
            if allowed["template_digest"] is None:
                raise ContractError("template_not_pinned")
            self._not_revoked(allowed)
        # A hosted service cannot prove its weights, so the profile may not claim them.
        elif any(allowed[name] is not None for name in ("manifest", "build_digest", "tokenizer_digest")):
            raise ContractError("identity_not_provable")
        facts["build_digest"] = allowed["build_digest"]
        return Identity(**{name: allowed[name] for name in Identity.__dataclass_fields__})

    def _not_revoked(self, allowed: dict[str, Any]) -> None:
        manifest = allowed["manifest"] or {}
        for item in (manifest.get("id"), manifest.get("digest"), allowed["build_digest"]):
            if item is not None and self.broker.store.is_revoked(item):
                raise ContractError("revoked")

    def _exportable(self, wanted: dict[str, Any], export: Export | None) -> None:
        if self.offline:
            raise ContractError("offline")
        if export is None:
            raise ContractError("export_not_approved")
        if wanted["data_class"] != "public":
            raise ContractError("data_class_exceeded")
        if wanted["redaction"] is None:
            raise ContractError("redaction_missing")

    @staticmethod
    def _ask(question: Callable[[], Any]) -> Any:
        try:
            return question()
        except Exception as error:
            raise _provider_error(error) from None

    def _count(self, call: Call) -> int:
        counted: int = self._ask(lambda: self.provider.count(call))
        if type(counted) is not int or counted < 0:
            raise ContractError("token_count_unavailable")
        return counted

    def _rights(
        self, wanted: dict[str, Any], allowed: dict[str, Any], rights: Mapping[str, Record],
        agent: str, now: str,
    ) -> None:
        operation = "external_inference" if allowed["route"] == "hosted" else "rag"
        for identity in wanted["sources"]:
            if identity not in rights:
                raise ContractError("rights_missing")
            with self.verifier.engine.using(
                rights[identity], principal=agent, operation=operation, identity=identity, now=now
            ):
                pass

    def _cross(self, request: Record, export: Export, agent: str, now: str) -> None:
        """Spend an independently reviewed permission to send exactly this request out."""
        envelope = request["envelope"]
        resource = {"id": envelope["subject"]["id"], "digest": envelope["digest"]}
        try:
            wanted = export.crossing["record"]["payload"]
            exact = wanted["action"] == "external_inference" and wanted["resource"] == resource
            holder = export.crossing["record"]["envelope"]["actor"]["id"]
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        if not exact:
            raise ContractError("resource_mismatch")
        if holder != agent:
            raise ContractError("holder_mismatch")
        crossing = self.gate.check(export.crossing, export.capability, review=export.review, now=now)
        if not crossing.allowed:
            raise ContractError(crossing.reason)

    # The call

    def _watch(
        self, lease: str, allowed: dict[str, Any], started: str
    ) -> tuple[Callable[[], None], list[str]]:
        """A check for every step, and the list of reasons it has given to stop."""
        deadline = parse_time(started) + timedelta(seconds=allowed["timeout_seconds"])
        ended: list[str] = []

        def step() -> None:
            try:
                now = self.clock()
                if parse_time(now) >= deadline:
                    raise ContractError("time_exceeded")
                self.broker.require_live(lease, now)
                self._not_revoked(allowed)
            except ContractError as error:
                ended.append(error.code)
                raise

        return step, ended

    def _call(self, call: Call, step: Callable[[], None], ended: list[str]) -> Reply:
        try:
            reply = self.provider.complete(call, step)
        except Exception as error:
            raise ContractError(ended[0]) if ended else _provider_error(error) from None
        # A provider that ignored the stop does not get its answer used.
        if ended:
            raise ContractError(ended[0])
        step()
        return reply

    # After the call

    def _accept(
        self, reply: Any, identity: Identity, wanted: dict[str, Any], tools: list[dict[str, Any]],
        counted: int, ceiling: dict[str, int], allowed: dict[str, Any], facts: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(reply, Reply) or any(
            type(count) is not int or not 0 <= count <= _MOST_TOKENS for count in (reply.input_tokens, reply.output_tokens)
        ):
            raise ContractError("malformed_reply")
        facts["usage"] = {
            "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
            "cost_microunits": _cost(allowed["price"], reply.input_tokens, reply.output_tokens),
        }
        # Asked again, because a server can load something else between two calls.
        if reply.identity != identity or self._ask(self.provider.describe) != identity:
            raise ContractError("identity_mismatch")
        # Fewer tokens than counted means that the prompt was cut.
        if reply.input_tokens != counted:
            raise ContractError("token_count_mismatch")
        if reply.output_tokens > wanted["max_output_tokens"]:
            raise ContractError("budget_exceeded")
        try:
            size = len(reply.text.encode()) + sum(
                len(part.encode()) for item in reply.tool_calls for part in (item.id, item.name, item.arguments)
            )
        except (AttributeError, TypeError, UnicodeEncodeError):
            raise ContractError("malformed_reply") from None
        if size > ceiling["output_bytes"]:
            raise ContractError("reply_too_large")
        if reply.finish == "length":
            raise ContractError("reply_truncated")
        if reply.finish not in ("stop", "tool_calls") or (
            (reply.finish == "tool_calls") != bool(reply.tool_calls)
        ):
            raise ContractError("malformed_reply")
        offered = {tool["name"]: tool["arguments"] for tool in tools}
        proposals = []
        for item in reply.tool_calls:
            if item.name not in offered:
                raise ContractError("unexpected_tool")
            if not _CALL_ID.fullmatch(item.id):
                raise ContractError("malformed_reply")
            arguments = read(item.arguments, offered[item.name], "invalid_tool_arguments")
            proposals.append(ToolProposal(item.id, item.name, arguments))
        if len({item.id for item in proposals}) != len(proposals) or len(proposals) > 64:
            raise ContractError("duplicate_tool_call")
        value = None
        if wanted["response"] is not None and not proposals:
            value = read(reply.text, wanted["response"], "invalid_structured_output")
        facts.update(response_digest=sha256(reply.text.encode()), tool_calls=len(proposals))
        return {"text": reply.text, "value": value, "tools": tuple(proposals)}

    def _record(
        self, state: str, reason: str, facts: dict[str, Any], inputs: list[dict[str, str]]
    ) -> Record:
        # COMPLETED says that a well-formed reply arrived, not that it is right.
        outcome = {"COMPLETED": "NOT_APPLICABLE", "REFUSED": "DENY"}.get(state, "FAIL")
        with self.ledger.transaction():
            record = seal(
                kind=RECEIPT,
                subject_id=f"inference:receipt:{self.ledger.count(RECEIPT) + 1}",
                payload={"schema_version": "1.0.0", "state": state, "reason": reason, **facts},
                purpose="evidence",
                actor={"id": "execution:gateway", "role": "gateway"},
                policy_epoch=self.ledger.epoch,
                created_at=self.clock(),
                inputs=inputs,
                outcome=outcome,
                reasons=[reason],
                invalidated_by=["model_revoked", "profile_changed"],
            )
            self.ledger.append(record)
        return record


def _provider_error(error: Exception) -> ContractError:
    """Keep only known codes. A provider's own message can contain the prompt."""
    code = error.code if isinstance(error, ContractError) else ""
    return ContractError(code if code in _PROVIDER_CODES else "provider_failed")


def _cost(price: dict[str, int], given: int, made: int) -> int:
    """Rounded up, so a budget is never too generous."""
    total = (
        price["input_microunits_per_kilotoken"] * given
        + price["output_microunits_per_kilotoken"] * made
    )
    return -(-total // 1000)
