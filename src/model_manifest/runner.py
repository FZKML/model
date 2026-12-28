"""The shape of a local runner, switched off, and a rehearsal of it with recorded answers (#162).

``LocalRunner`` is where an engine would go. It refuses everything. A rehearsal takes only a ``RecordedRunner``, which
answers from memory. Turning the real one on is a separate change to the gateway (#19) that people have to authorize.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NoReturn, Protocol, TypeVar

from fzkml_common import ContractError, Record, reference, seal

from .pilot import Material, preflight, workload_digest
from .verify import Verifier

REHEARSAL = "model.pilot_rehearsal"
_Said = TypeVar("_Said")
STARTS = ("cold", "warm")
_CODES = frozenset({
    "context_exceeded", "execution_disabled", "identity_changed", "identity_mismatch", "malformed_reply", "no_recording", "out_of_memory",
    "reply_too_large", "reply_truncated", "time_exceeded", "token_count_mismatch",
})
"""All that a failure may say. Anything else becomes ``runner_failed``, because it could quote a prompt."""


@dataclass(frozen=True)
class Served:
    """What the runner says is loaded, at one step."""

    build: str
    tokenizer: str
    template: str
    runtime: str
    engine_lock: str
    host: str


@dataclass(frozen=True)
class Counted:
    served: Served
    tokens: int


@dataclass(frozen=True)
class Answered:
    served: Served
    finish: str
    text: str = field(repr=False)
    input_tokens: int
    output_tokens: int


class Runner(Protocol):
    boundary: str

    def load(self, role: str, start: str) -> Served: ...

    def count(self, role: str, request: Record) -> Counted:
        """Exact prompt tokens after the template, or raise. Never an estimate."""

    def generate(self, role: str, request: Record) -> Answered: ...


class LocalRunner:
    """Where a real engine would go. There is no setting, argument or variable that turns it on."""

    boundary = "local"

    def _off(self, *_: Any) -> NoReturn:
        raise ContractError("execution_disabled")

    load = count = generate = _off


@dataclass(frozen=True)
class Recording:
    """One invented answer. An error stands for a runner that fails at that step."""

    counted: Counted | Exception
    answered: Answered | Exception = field(default_factory=lambda: ContractError("no_recording"))


class RecordedRunner:
    boundary = "recorded"

    def __init__(self, loaded: Mapping[str, Served | Exception], recordings: Mapping[tuple[str, str], Recording]) -> None:
        self._loaded, self._recordings = dict(loaded), dict(recordings)

    def _find(self, role: str, request: Record) -> Recording:
        found = self._recordings.get((role, request["envelope"]["digest"]))
        if found is None:
            raise ContractError("no_recording")
        return found

    def load(self, role: str, start: str) -> Served:
        return _said(self._loaded.get(role, ContractError("no_recording")))

    def count(self, role: str, request: Record) -> Counted:
        return _said(self._find(role, request).counted)

    def generate(self, role: str, request: Record) -> Answered:
        return _said(self._find(role, request).answered)


def _said(value: _Said | Exception) -> _Said:
    if isinstance(value, Exception):
        raise value
    return value


@dataclass(frozen=True)
class Rehearsal:
    record: Record
    preflight: Record
    answers: Mapping[tuple[str, str, int, str], str] = field(repr=False)
    """Recorded text by arm, start, attempt and request. In memory only."""


class _Failed(Exception):
    def __init__(self, stage: str, code: str) -> None:
        self.stage, self.code = stage, code


def rehearse(
    plan: Record, material: Material, verifier: Verifier, runner: Runner, requests: Mapping[str, Sequence[Record]], now: str,
) -> Rehearsal:
    """Walk every arm through the same requests, cold and warm. A failed answer stays failed: no other arm takes over."""
    # A subclass could reach something, so exactly this class.
    if type(runner) is not RecordedRunner:
        raise ContractError("execution_disabled")
    report = preflight(plan, material, verifier, now)
    if report["payload"]["status"] != "REHEARSAL_ONLY":
        raise ContractError("preflight_not_passed", report["payload"]["status"].lower())
    body = plan["payload"]
    arms = {item["role"]: item for item in body["arms"]}
    if set(requests) != set(arms):
        raise ContractError("unequal_workload")
    for asked in requests.values():
        if len(asked) != body["prompts"] or workload_digest(asked) != body["workload"]:
            raise ContractError("unequal_workload")
        if len({item["envelope"]["digest"] for item in asked}) != len(asked):
            raise ContractError("repeated_request")
        for item in asked:
            if not set(item["payload"]["sources"]) <= set(body["sources"]):
                raise ContractError("source_not_planned")
            if item["payload"]["max_output_tokens"] > body["budget"]["max_output_tokens"]:
                raise ContractError("budget_exceeded")
    permission = material.permission["record"]["envelope"]["digest"]
    try:
        verifier.authority.store.spend(permission)
    except ContractError:
        raise ContractError("permission_replayed") from None

    rows, failures, answers = [], [], {}
    for role, arm in arms.items():
        wanted = Served(arm["build"], arm["tokenizer"], arm["template"], arm["runtime"], arm["engine_lock"], body["host"])
        for start in STARTS:
            row = {"role": role, "start": start, "asked": 0, "answered": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0}
            for attempt in range(1, body["starts"][start] + 1):
                for item in requests[role]:
                    row["asked"] += 1
                    digest = item["envelope"]["digest"]
                    try:
                        answer = _ask(runner, role, start, item, wanted, arm["context_tokens"])
                    except _Failed as failure:
                        row["failed"] += 1
                        failures.append({
                            "role": role, "start": start, "attempt": attempt, "request": digest, "stage": failure.stage, "code": failure.code,
                        })
                        continue
                    row["answered"] += 1
                    row["input_tokens"] += answer.input_tokens
                    row["output_tokens"] += answer.output_tokens
                    answers[role, start, attempt, digest] = answer.text
            rows.append(row)
    if len(failures) > 2000:
        raise ContractError("too_many_failures")
    record = seal(
        kind=REHEARSAL, subject_id=f"{plan['envelope']['subject']['id']}:rehearsal", purpose="synthetic_test",
        actor={"id": "producer:pilot", "role": "producer"}, policy_epoch=verifier.authority.store.epoch, created_at=now,
        inputs=[reference("plan", plan), reference("preflight", report)], outcome="NO_DECISION", reasons=["recorded_answers"],
        payload={
            "schema_version": "1.0.0", "plan": plan["envelope"]["digest"], "preflight": report["envelope"]["digest"], "permission": permission,
            "recorded": True, "executed": False, "measured": None, "fallbacks": 0, "arms": rows, "failures": failures,
        },
    )
    return Rehearsal(record, report, answers)


def _ask(runner: Runner, role: str, start: str, request: Record, wanted: Served, context: int) -> Answered:
    """One request, one attempt. The runner has to say the same about itself at every step."""

    def step(stage: str, work: Any, *arguments: Any) -> Any:
        try:
            return work(*arguments)
        except ContractError as error:
            raise _Failed(stage, error.code if error.code in _CODES else "runner_failed") from None
        except Exception:  # Its own message can contain the prompt.
            raise _Failed(stage, "runner_failed") from None

    if step("load", runner.load, role, start) != wanted:
        raise _Failed("load", "identity_mismatch")
    counted = step("count", runner.count, role, request)
    if type(counted) is not Counted or type(counted.tokens) is not int or counted.tokens < 1:
        raise _Failed("count", "malformed_reply")
    if counted.served != wanted:
        raise _Failed("count", "identity_changed")
    most = request["payload"]["max_output_tokens"]
    if counted.tokens + most > context:
        raise _Failed("count", "context_exceeded")
    answer = step("generate", runner.generate, role, request)
    if type(answer) is not Answered or type(answer.text) is not str or any(
        type(value) is not int or value < 0 for value in (answer.input_tokens, answer.output_tokens)
    ):
        raise _Failed("reply", "malformed_reply")
    if answer.served != wanted:
        raise _Failed("reply", "identity_changed")
    if answer.input_tokens != counted.tokens:
        raise _Failed("reply", "token_count_mismatch")
    if answer.output_tokens > most:
        raise _Failed("reply", "reply_too_large")
    if answer.finish != "stop":
        raise _Failed("reply", "reply_truncated" if answer.finish == "length" else "malformed_reply")
    return answer
