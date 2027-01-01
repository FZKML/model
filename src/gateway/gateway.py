"""Decide one inference call, make it at most once, and check what came back.

Only mock providers are accepted. A real one needs authorization and a change to this file.
"""

import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from broker import Broker, Grant
from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify
from fzkml_common.ledger import refuse_nested
from model_manifest import Verifier, build_digest, tokenizer_digest
from trust_boundary import Gate
from trust_boundary.labels import CLASSES, Label

from .attempts import NOTHING, OPERATION, Attempts, Books, run_name
from .local_serving import LocalServing
from .messages import Message, check_messages, messages_digest
from .provider import Call, Identity, Provider, Reply
from .shapes import check_fields, read
from .supervise import Outcome, supervise

PROFILE, REQUEST, RECEIPT = (f"inference.{name}" for name in ("profile", "request", "receipt"))
# Codes a provider may report itself. Anything else it raises becomes provider_failed.
_PROVIDER_CODES = {
    "identity_mismatch", "malformed_reply", "network_disabled", "redirect_refused", "reply_too_large",
    "structured_output_unsupported", "token_count_unavailable", "tokenizer_mismatch", "transport_mismatch", "unexpected_destination",
}
_CANCELLED = {
    "already_settled", "attempt_superseded", "clock_moved_back", "executor_stalled", "lease_ended",
    "lease_expired", "revoked", "stale_policy_epoch", "stale_restore", "stopped", "time_exceeded",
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


def reply_digest(text: str, tools: Sequence[ToolProposal]) -> str:
    """What ``response_digest`` in a receipt stands for: the text, and with it any tool the model asked for."""
    if not tools:
        return sha256(text.encode())
    called = [{"id": item.id, "name": item.name, "arguments": dict(item.arguments)} for item in tools]
    return sha256(canonical({"text": text, "tools": called}))


@dataclass(frozen=True)
class Result:
    record: Record
    text: str | None = field(default=None, repr=False)
    value: Mapping[str, Any] | None = field(default=None, repr=False)
    tools: tuple[ToolProposal, ...] = ()
    label: Label = Label()
    """Generated text is never trusted, and is at least as sensitive as the prompt."""
    attempt: Record | None = None
    """What was stored about this attempt (``inference.attempt``). None if it never began."""
    seconds: Mapping[str, float] = field(default_factory=dict)
    """Measured time of each stage: authorize, count, generate, settle. Never in a record."""

    @property
    def state(self) -> str:
        return str(self.record["payload"]["state"])

    @property
    def reason(self) -> str:
        return str(self.record["payload"]["reason"])


class Gateway:
    poll_seconds = 0.2
    """How often permission is checked while a provider reports no progress."""
    grace_seconds = 0.5
    """How long a provider gets to stop before its call is abandoned."""

    def __init__(
        self, broker: Broker, gate: Gate, verifier: Verifier, provider: Provider,
        clock: Callable[[], str], *, offline: bool = True, budget: Any = None,
    ) -> None:
        """``budget`` is a ``Budget`` (#40) on the governance store. Without one, only the broker reserves."""
        if provider.boundary != "mock":
            raise ContractError("execution_disabled")
        # One stop, one revocation list and one epoch for every check below.
        if not broker.store is gate.store is verifier.authority.store is verifier.engine.store:
            raise ContractError("different_store")
        if budget is not None and budget.records.db is not broker.store.db:
            raise ContractError("different_store")
        self.broker = broker
        self.gate = gate
        self.verifier = verifier
        self.provider = provider
        self.clock = clock
        self.offline = offline
        self.ledger = broker.ledger
        self.budget = budget
        self.attempts = Attempts(self.ledger)
        self.books = Books(broker, budget)
        self._abandoned: list[tuple[Record | None, threading.Thread]] = []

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
        run = _Run(facts, inputs)
        result: dict[str, Any] = {}
        try:
            run.now = now = self.clock()
            parse_time(now)
            self._free(now)
            wanted, allowed = self._documents(request, profile, facts, inputs, now)
            if isinstance(self.provider, LocalServing):
                if not self.offline:
                    raise ContractError("execution_disabled")
                self._serving_current(now)
                inputs.append(self.provider.bind(request, profile["record"], decision))
            run.until = time.monotonic() + allowed["timeout_seconds"]
            label = self._content(wanted, allowed, messages)
            identity = self._model(allowed, model, facts, now)
            if self._describe(run) != identity:
                raise ContractError("identity_mismatch")
            if allowed["route"] == "hosted":
                self._exportable(wanted, export)
            digest = request["envelope"]["digest"]
            # Stored first. Whatever happens from here on, this attempt can be found again.
            run.attempt = self._intend(decision, digest, allowed, facts, now)
            self._reserve(run, now)
            grant = self.broker.redeem(decision, operation=OPERATION, subject=digest, now=now, tracked=True)
            run.advance(self.attempts, "AUTHORIZED")
            agent = grant.lease["agent"]
            self._rights(wanted, allowed, rights or {}, agent, now)
            if export is not None:
                self._cross(request, "external_inference", export, agent, now)
            # Counting already shows the prompt to the provider, so every permission comes first.
            offered = [tool for tool in allowed["tools"] if tool["name"] in wanted["tools"]]
            call = Call(
                allowed["served_name"], messages, tuple(deepcopy(offered)),
                deepcopy(wanted["response"]), wanted["max_output_tokens"], **wanted["sampling"],
            )
            step = self._watch(grant, allowed, run)
            step()
            run.advance(self.attempts, "COUNTING")
            run.stage("authorize")
            facts["provider_called"] = True
            counted = self._count(call, step, run)
            run.stage("count")
            if counted + wanted["max_output_tokens"] > allowed["context_tokens"]:
                raise ContractError("context_exceeded")
            most = _cost(allowed["price"], counted, wanted["max_output_tokens"])
            if (
                counted + wanted["max_output_tokens"] > grant.ceiling["tokens"]
                or most > grant.ceiling["cost_microunits"]
            ):
                raise ContractError("budget_exceeded")
            step()
            run.advance(self.attempts, "GENERATING", generation="unknown")
            reply = self._call(call, step, run)
            run.stage("generate")
            result = self._accept(reply, identity, wanted, offered, counted, grant.ceiling, allowed, run)
            result["label"] = Label(label.data_class, trusted=False)
            state, reason = "COMPLETED", "reply_accepted"
        except ContractError as error:
            reason, result = error.code, {}
            state = "REFUSED"
            if run.state in ("COUNTING", "GENERATING") and reason in _CANCELLED:
                state = "CANCELLED"
            elif run.state == "GENERATING":
                state = "FAILED"
        return self._finish(state, reason, run, result)

    # The attempt

    def _intend(
        self, decision: Any, request: str, allowed: dict[str, Any], facts: dict[str, Any], now: str
    ) -> Record:
        """Check that the decision is for this request, and store that it is about to be used."""
        verify(decision)
        held = decision["payload"]
        stored = self.ledger.get(decision["envelope"]["digest"])
        if stored != decision or decision["envelope"]["kind"] != "task.decision":
            raise ContractError("unknown_decision")
        if not held["allowed"] or held["reserved"] is None:
            raise ContractError("decision_denied")
        if held["operation"] != OPERATION:
            raise ContractError("operation_mismatch")
        if held["subject"] != request:
            raise ContractError("resource_mismatch")
        facts["lease"] = held["lease"]
        end = parse_time(now) + timedelta(seconds=allowed["timeout_seconds"])
        return self.attempts.create({
            **{name: facts[name] for name in ("request", "profile", "build_digest", "lease", "route", "backend")},
            "decision": decision["envelope"]["digest"], "reserved": held["reserved"],
            "budget": None if self.budget is None else self.budget.name,
            "deadline": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }, now)

    def _reserve(self, run: "_Run", now: str) -> None:
        """Hold the highest cost of this attempt in the budget, before the permission is spent."""
        item = run.held["payload"]
        if self.budget is not None:
            self.budget.admit(run_name(item["request"]), item["number"], item["reserved"]["cost_microunits"], now)
        run.advance(self.attempts, "RESERVED")

    def _finish(self, state: str, reason: str, run: "_Run", result: dict[str, Any]) -> Result:
        """Store how it ended, then tell the broker and the budget. Only then is anything returned."""
        run.now = self.clock()
        with self.ledger.transaction():
            if run.attempt is not None and self.attempts.moved(run.attempt):
                # Recovery has already said that this answer is not known, and that stands.
                state, reason, result = "CANCELLED", "attempt_superseded", {}
            record = self._record(state, reason, run)
            if run.attempt is not None:
                if reason == "attempt_superseded":
                    run.attempt = self.attempts.again(run.attempt)
                else:
                    run.end(self.attempts, reason, record["envelope"]["digest"])
        if run.thread is not None:
            self._abandoned.append((run.attempt, run.thread))
        if run.attempt is not None:
            # This process can confirm that its own provider returned, even if recovery recorded
            # the terminal state while the call was still outstanding.
            self._close(run.attempt, run.now, stopped=run.thread is None)
        run.stage("settle")
        return Result(record, attempt=run.attempt, seconds=run.seconds, **result)

    def _close(self, attempt: Record, now: str, stopped: bool = False) -> None:
        try:
            self.books.close(attempt, now, stopped)
        except ContractError:
            # The attempt says everything that recovery needs in order to finish this.
            return

    def _free(self, now: str) -> None:
        """A call that was given up on may still run. There is no second one until it has stopped."""
        if any(thread.is_alive() for _, thread in self._abandoned):
            raise ContractError("provider_busy")
        while self._abandoned:
            attempt, _ = self._abandoned.pop()
            if attempt is not None:
                self._close(self.attempts.again(attempt), now, stopped=True)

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

    def _ask(self, question: Callable[[Callable[[], None]], Any], step: Callable[[], None], run: "_Run") -> Any:
        """One provider call that ends in time, whatever the provider does."""
        found: Outcome = supervise(question, step, run.until, poll=self.poll_seconds, grace=self.grace_seconds)
        run.thread = found.abandoned
        if found.ended is not None:
            # A provider that ignored the stop does not get its answer used.
            run.quarantine(found.value)
            raise ContractError(found.ended)
        if found.error is not None:
            if not isinstance(found.error, Exception):
                raise found.error
            raise _provider_error(found.error) from None
        return found.value

    def _describe(self, run: "_Run") -> Any:
        return self._ask(lambda _: self.provider.describe(), lambda: None, run)

    def _count(self, call: Call, step: Callable[[], None], run: "_Run") -> int:
        counted: int = self._ask(lambda inner: self.provider.count(call, inner), step, run)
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

    def admit_context(self, evidence: Record, crossing: Any, capability: Any, *, agent: str, now: str) -> None:
        """Spend the permission to put exactly this evidence before the model of ``agent`` (``e04``)."""
        self._cross(evidence, "read_context", Export(crossing, capability, None), agent, now)

    def _cross(self, about: Record, action: str, export: Export, agent: str, now: str) -> None:
        """Spend a permission for exactly this record. Sending one out also needs an independent review."""
        envelope = about["envelope"]
        resource = {"id": envelope["subject"]["id"], "digest": envelope["digest"]}
        try:
            wanted = export.crossing["record"]["payload"]
            exact = wanted["action"] == action and wanted["resource"] == resource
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

    def _watch(self, grant: Grant, allowed: dict[str, Any], run: "_Run") -> Callable[[], None]:
        """A check for every step."""
        deadline = run.held["payload"]["deadline"]
        seen = run.now

        def step() -> None:
            nonlocal seen
            now = self.clock()
            parse_time(now)
            if now >= deadline:
                raise ContractError("time_exceeded")
            if now == seen:
                if self.broker.store.is_revoked(grant.decision):
                    raise ContractError("revoked")
                self.broker.require_live(grant.lease_id, now)
            else:
                # Also tells the broker that this executor still runs. Once per second is enough.
                self.broker.alive(grant.decision, now)
                seen = run.now = now
            self._not_revoked(allowed)
            self._serving_current(now)

        return step

    def _serving_current(self, now: str) -> None:
        if isinstance(self.provider, LocalServing):
            store = self.broker.store
            self.provider.require_current(now, store.epoch, store.is_revoked)

    def _call(self, call: Call, step: Callable[[], None], run: "_Run") -> Any:
        reply = self._ask(lambda inner: self.provider.complete(call, inner), step, run)
        try:
            step()
        except ContractError:
            run.quarantine(reply)
            raise
        return reply

    # After the call

    def _accept(
        self, reply: Any, identity: Identity, wanted: dict[str, Any], tools: list[dict[str, Any]],
        counted: int, ceiling: dict[str, int], allowed: dict[str, Any], run: "_Run",
    ) -> dict[str, Any]:
        run.generation = "done"
        try:
            return self._read(reply, identity, wanted, tools, counted, ceiling, allowed, run)
        except ContractError:
            run.quarantine(reply)
            raise

    def _read(
        self, reply: Any, identity: Identity, wanted: dict[str, Any], tools: list[dict[str, Any]],
        counted: int, ceiling: dict[str, int], allowed: dict[str, Any], run: "_Run",
    ) -> dict[str, Any]:
        facts = run.facts
        if not isinstance(reply, Reply) or any(
            type(count) is not int or not 0 <= count <= _MOST_TOKENS for count in (reply.input_tokens, reply.output_tokens)
        ):
            raise ContractError("malformed_reply")
        facts["usage"] = {
            "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
            "cost_microunits": _cost(allowed["price"], reply.input_tokens, reply.output_tokens),
        }
        # Asked again, because a server can load something else between two calls.
        if reply.identity != identity or self._describe(run) != identity:
            raise ContractError("identity_mismatch")
        # Fewer tokens than counted means that the prompt was cut.
        if reply.input_tokens != counted:
            raise ContractError("token_count_mismatch")
        try:
            size = len(reply.text.encode()) + sum(
                len(part.encode()) for item in reply.tool_calls for part in (item.id, item.name, item.arguments)
            )
        except (AttributeError, TypeError, UnicodeEncodeError):
            raise ContractError("malformed_reply") from None
        # Known from here on: the right model reported it, for the prompt that was counted.
        run.usage = {**facts["usage"], "output_bytes": size}
        if reply.output_tokens > wanted["max_output_tokens"]:
            raise ContractError("budget_exceeded")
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
            if isinstance(self.provider, LocalServing):
                self.provider.check_proposal(arguments)
            proposals.append(ToolProposal(item.id, item.name, arguments))
        if len({item.id for item in proposals}) != len(proposals) or len(proposals) > 64:
            raise ContractError("duplicate_tool_call")
        value = None
        if wanted["response"] is not None and not proposals:
            value = read(reply.text, wanted["response"], "invalid_structured_output")
        facts.update(response_digest=reply_digest(reply.text, proposals), tool_calls=len(proposals))
        return {"text": reply.text, "value": value, "tools": tuple(proposals)}

    def _record(self, state: str, reason: str, run: "_Run") -> Record:
        # COMPLETED says that a well-formed reply arrived, not that it is right.
        outcome = {"COMPLETED": "NOT_APPLICABLE", "REFUSED": "DENY"}.get(state, "FAIL")
        with self.ledger.transaction():
            record = seal(
                kind=RECEIPT,
                subject_id=f"inference:receipt:{self.ledger.count(RECEIPT) + 1}",
                payload={"schema_version": "1.0.0", "state": state, "reason": reason, **run.facts},
                purpose="evidence",
                actor={"id": "execution:gateway", "role": "gateway"},
                policy_epoch=self.ledger.epoch,
                created_at=run.now,
                inputs=run.inputs,
                outcome=outcome,
                reasons=[reason],
                invalidated_by=["model_revoked", "profile_changed"],
            )
            self.ledger.append(record)
        return record


@dataclass
class _Run:
    """What is known about the attempt being made. Everything that must last is in its record."""

    facts: dict[str, Any]
    inputs: list[dict[str, str]]
    now: str = ""
    until: float = 0.0
    attempt: Record | None = None
    generation: str = "none"
    usage: dict[str, int] | None = None
    quarantined: dict[str, Any] | None = None
    thread: threading.Thread | None = None
    seconds: dict[str, float] = field(default_factory=dict)
    since: float = field(default_factory=time.perf_counter)

    @property
    def held(self) -> Record:
        assert self.attempt is not None
        return self.attempt

    @property
    def state(self) -> str | None:
        return None if self.attempt is None else str(self.attempt["payload"]["state"])

    def stage(self, name: str) -> None:
        now = time.perf_counter()
        self.seconds[name], self.since = now - self.since, now

    def advance(self, attempts: Attempts, state: str, **changes: Any) -> None:
        self.attempt = attempts.advance(self.held, state, self.now, **changes)
        self.generation = self.attempt["payload"]["generation"]

    def quarantine(self, reply: Any) -> None:
        """An answer that arrived and must not be used. Only its digest and size are kept."""
        text = getattr(reply, "text", None)
        try:
            data = text.encode() if isinstance(text, str) else None
        except UnicodeEncodeError:
            data = None
        if data is not None:
            self.generation = "done"
            self.quarantined = {"digest": sha256(data), "bytes": len(data)}

    def end(self, attempts: Attempts, reason: str, receipt: str) -> None:
        """The last state. Usage is null as soon as a provider may have worked and did not say how much."""
        if self.state == "GENERATING":
            if self.usage is not None:
                state = "SETTLED"
            elif reason in _CANCELLED and self.thread is None:
                state = "CANCELLED"
            else:
                state = "INDETERMINATE"
        else:
            state = "CANCELLED"
        usage = self.usage if self.facts["provider_called"] else NOTHING
        self.advance(
            attempts, state, reason=reason, receipt=receipt, usage=usage, generation=self.generation,
            quarantined=self.quarantined, provider_stopped=self.thread is None,
            settled_by=None if usage is None else "gateway",
        )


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
