"""Run a plan: routing decides what is tried, the gateway makes each attempt, observability counts all of them."""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, seal, sha256, verify
from gateway import Identity, Result
from gateway.adapters import ADAPTERS, HttpResponse
from gateway.offline import OfflineProvider, ScriptedTransport
from observability import Budget, Metrics, run_key, summarize
from observability.collect import ATTEMPT as METRIC, REVIEW
from observability.summary import STAGES, UNITS
from routing import MockProvider, Reply, Trial, Unavailable, components_digest, run

from .baseline import code_digest, solve
from .plan import PLAN, Work, pinned, prompts_digest, routing_plan, work_for
from .report import ATTEMPT, build
from .script import Clock, Review, Step, timed

_COMPLETIONS = "/v1/chat/completions"
_CLASSES = {
    "repository_comprehension": "indexing", "research_accuracy": "retrieval", "routine_fix": "patch",
    "multi_file_feature": "patch", "mandatory_calculation": "analysis", "privacy_security": "review",
    "rust_os_evidence": "review", "regression_detection": "testing",
    # The slices of src/scorecard/specialist.py
    "rust_features": "analysis", "change_impact": "analysis", "experiment_provenance": "analysis", "privacy_evidence": "review",
    "checker_scope": "review", "citation_abstention": "retrieval", "commitment_openings": "analysis", "secure_aggregation": "analysis",
    "privacy_totals": "analysis", "rust_integers": "analysis", "os_evidence": "review", "test_regressions": "testing",
}
# What routing found wrong with an answer that the gateway accepted.
_UNUSABLE = {"timed_out": "TOO_LATE", "over_memory": "OVER_MEMORY", "over_budget": "OVER_BUDGET"}
_METRIC_STATES = {
    "COMPLETED": "COMPLETED", "FAILED": "FAILED", "REFUSED": "FAILED", "CANCELLED": "CANCELLED", "TIMED_OUT": "TIMED_OUT",
    "TOO_LATE": "TIMED_OUT", "OVER_MEMORY": "LIMIT_EXCEEDED", "OVER_BUDGET": "LIMIT_EXCEEDED", "BUDGET_STOP": "LIMIT_EXCEEDED",
}


@dataclass(frozen=True)
class Arm:
    """One written provider and the way to its gateway."""

    manifest: Record
    profile: Record
    script: Mapping[str, Sequence[Step]]
    """Task, then one step per attempt. An attempt without a step gets no answer."""
    ask: Callable[[OfflineProvider, str], Result]
    """Send this prompt once through a gateway around this provider, under ``profile`` and with ``clock``."""
    clock: Clock


@dataclass(frozen=True)
class Replay:
    report: Record
    attempts: list[Record]
    """Every attempt, for a look behind the totals. Opaque ids only."""
    ledger: Ledger
    """The reports and summaries of #40."""
    trials: Mapping[str, Mapping[str, Trial]]


@dataclass(frozen=True)
class _Row:
    run: str
    number: int
    state: str
    reason: str
    ran: bool
    """Whether anything worked on an answer. A refusal or a budget stop did not."""
    calls: int = 0
    receipt: str | None = None
    elapsed_ms: int | None = None
    input_tokens: int | None = 0
    output_tokens: int | None = 0
    cost_micros: int | None = 0
    peak_bytes: int | None = None
    accelerator_bytes: int | None = None
    charged_ms: int = 0
    charged_micros: int = 0


class _Entries(Sequence[Any]):
    """A routing script that is written while it is read, so that only one place decides whether to try again."""

    def __init__(self, attempts: int, make: Callable[[int], Reply | Unavailable]) -> None:
        self._attempts, self._make = attempts, make

    def __len__(self) -> int:
        return self._attempts

    def __getitem__(self, at: Any) -> Any:
        return self._make(at + 1)


class _Runner:
    def __init__(self, name: str, rules: Mapping[str, Any], secret: bytes, budget: Budget, now: str) -> None:
        self.name, self.rules, self.caps = name, rules, rules["caps"]
        self.secret, self.budget, self.now = secret, budget, now
        self.rows: dict[str, list[_Row]] = {}
        self.phases: dict[tuple[str, int], tuple[int | None, int | None]] = {}
        """Loading and generation time of an attempt. They go to the metrics of #40 and not into the attempt record."""

    def key(self, task: str) -> str:
        return run_key(self.secret, f"{self.name}/{task}")

    def entries(self, task: Work) -> _Entries:
        return _Entries(self.caps["attempts"], lambda number: self.attempt(task, number))

    def attempt(self, task: Work, number: int) -> Reply | Unavailable:
        raise NotImplementedError

    def keep(self, task: str, row: _Row, text: str | None) -> Reply | Unavailable:
        """Remember what is known. Hand routing the worst case for what is not, so that no gap looks cheap or quick."""
        earlier = self.rows.setdefault(task, [])
        rest = max(self.caps["task_ms"] - sum(item.charged_ms for item in earlier), 0)
        late = row.elapsed_ms if row.elapsed_ms is not None else rest if row.ran else 0
        row = replace(row, charged_ms=late)
        earlier.append(row)
        if text is None:
            return Unavailable(late, row.charged_micros)
        peak = self.caps["peak_bytes"] if row.peak_bytes is None else row.peak_bytes
        return Reply(
            text, late, peak, row.charged_micros, prompt_tokens=row.input_tokens, output_tokens=row.output_tokens,
            peak_accelerator_bytes=row.accelerator_bytes,
        )


class _Rules(_Runner):
    """The baseline. Its time and memory are not measured here, so they stay missing."""

    def attempt(self, task: Work, number: int) -> Reply | Unavailable:
        return self.keep(task.id, _Row(self.key(task.id), number, "COMPLETED", "rules_applied", True), solve(task.prompt))


class _Written(_Runner):
    def __init__(self, arm: Arm, seen: set[str], *args: Any) -> None:
        super().__init__(*args)
        self.arm, self.seen = arm, seen
        said = arm.profile["payload"]
        self.identity = Identity(**{name: said[name] for name in Identity.__dataclass_fields__})
        self.adapter = ADAPTERS[said["backend"]]
        limits, price = self.rules["limits"], said["price"]
        made = limits["max_output_tokens"]
        given = max(limits["context_tokens"] - made, 0)
        # The most that one attempt can cost under this profile, whatever its prompt is.
        self.ceiling = -(-(
            price["input_microunits_per_kilotoken"] * given + price["output_microunits_per_kilotoken"] * made
        ) // 1000)

    def attempt(self, task: Work, number: int) -> Reply | Unavailable:
        run = self.key(task.id)
        try:
            self.budget.admit(run, number, self.ceiling, self.now)
        except ContractError as error:
            if error.code != "budget_overrun":
                raise
            return self.keep(task.id, _Row(run, number, "BUDGET_STOP", error.code, False), None)
        steps = self.arm.script.get(task.id, ())
        row, text = self._call(task, run, number, steps[number - 1] if number <= len(steps) else None)
        held = self.budget.settle(run, number, row.cost_micros, self.now)
        return self.keep(task.id, replace(row, charged_micros=held["payload"]["charged"]), text)

    def _call(self, task: Work, run: str, number: int, step: Step | None) -> tuple[_Row, str | None]:
        answers: list[Any] = []
        if step is not None:
            counted = json.dumps({self.adapter.count_field: step.prompt_tokens}).encode()
            answers = [HttpResponse(200, self.identity.destination, counted), timed(step, self.arm.clock)]
        transport = ScriptedTransport(answers)
        self.arm.clock.reset()
        result = self.arm.ask(OfflineProvider(self.identity, transport), task.prompt)
        self.arm.clock.reset()
        said = self._receipt(result)
        asked = self._asked(transport, task.prompt)
        state = "TIMED_OUT" if (result.state, result.reason) == ("CANCELLED", "time_exceeded") else result.state
        row = _Row(run, number, state, result.reason, asked, int(asked), result.record["envelope"]["digest"])
        if step is not None and asked:
            self.phases[run, number] = (step.load_ms, step.generation_ms)
            usage = said["usage"] or dict.fromkeys(("input_tokens", "output_tokens", "cost_microunits"))
            row = replace(
                row, elapsed_ms=step.elapsed_ms, peak_bytes=step.peak_bytes, accelerator_bytes=step.accelerator_bytes,
                input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"], cost_micros=usage["cost_microunits"],
            )
        return row, result.text if result.state == "COMPLETED" else None

    def _receipt(self, result: Result) -> dict[str, Any]:
        verify(result.record)
        envelope, said = result.record["envelope"], result.record["payload"]
        if envelope["kind"] != "inference.receipt" or envelope["digest"] in self.seen:
            raise ContractError("receipt_not_fresh")
        self.seen.add(envelope["digest"])
        if said["profile"] != self.arm.profile["envelope"]["digest"]:
            raise ContractError("manifest_mismatch")
        payload: dict[str, Any] = said
        return payload

    def _asked(self, transport: ScriptedTransport, prompt: str) -> bool:
        """Whether an answer was asked for, and that every request was the planned one and no easier."""
        requests = [(item.path, json.loads(item.body)) for item in transport.sent]
        if any(
            (body["model"], body["messages"]) != (self.identity.served_name, [{"role": "user", "content": prompt}])
            for _, body in requests
        ):
            raise ContractError("workload_mismatch")
        asked = [body for path, body in requests if path == _COMPLETIONS]
        wanted = (self.rules["seed"], 0, self.rules["limits"]["max_output_tokens"])
        if any((body["seed"], body["temperature"], body[self.adapter.limit_field]) != wanted for body in asked):
            raise ContractError("workload_mismatch")
        return bool(asked)


def replay(
    record: Record, arms: Mapping[str, Arm], *, reviews: Mapping[str, Mapping[str, Review]], secret: bytes, now: str,
) -> Replay:
    """Replay the plan. The same input gives the same bytes, in whatever order arms and scripts arrive.

    ``reviews`` says, per arm and task, what looking at an answer took. It counts only where there was an answer.
    ``secret`` names the runs (#40). Nothing returned holds a prompt, an answer or a task name except ``trials``.
    """
    verify(record)
    if record["envelope"]["kind"] != PLAN:
        raise ContractError("unknown_kind")
    rules = record["payload"]
    wanted = {arm["id"]: arm for arm in rules["arms"]}
    if set(arms) != set(wanted):
        raise ContractError("arm_missing" if set(wanted) - set(arms) else "plan_mismatch")
    known = {name: work_for(name) for name in rules["tasks"]}
    if prompts_digest(list(known.values())) != rules["prompts"]:
        raise ContractError("plan_mismatch")  # The generator changed since the plan was made.
    if rules["baseline"]["code"] != code_digest():
        raise ContractError("component_mismatch")
    names = [rules["baseline"]["id"], *sorted(wanted)]
    if set(reviews) - set(names) or any(set(row) - set(known) for row in (*reviews.values(), *(arm.script for arm in arms.values()))):
        raise ContractError("plan_mismatch")
    for name, arm in arms.items():
        if (pinned(arm.manifest), pinned(arm.profile)) != (wanted[name]["manifest"], wanted[name]["profile"]):
            raise ContractError("manifest_mismatch")

    trial_plan = routing_plan(record)
    pins = {arm["id"]: arm for arm in trial_plan["payload"]["arms"]}
    ledger, seen = Ledger(), set[str]()
    runners: dict[str, _Runner] = {}
    for name in names:
        common = (name, rules, secret, Budget(ledger, name, rules["caps"]["arm_cost_micros"]), now)
        runners[name] = _Written(arms[name], seen, *common) if name in arms else _Rules(*common)
    trials = run(
        trial_plan,
        {name: MockProvider(pins[name]["components"], {task: runner.entries(known[task]) for task in known}, []) for name, runner in runners.items()},
        {task: known[task].prompt for task in known},
    )
    rows = {name: _reconciled(runner, trials[name]) for name, runner in runners.items()}
    summaries = {
        name: _observed(ledger, runners[name], rows[name], trials[name], known, reviews.get(name, {}),
                        components_digest(pins[name]) if name in arms else None, now)
        for name in names
    }
    # The ids are opaque and sorted, so the list does not tell which attempts belong to one task in two arms.
    attempts = [
        seal(
            kind=ATTEMPT, subject_id=f"trial_replay:{row.run}/{row.number}",
            payload={
                "schema_version": "1.0.0", "synthetic": True, "arm": name, "attempt": row.number,
                **{field: value for field, value in vars(row).items() if field != "number"},
            },
            purpose="evaluation", actor={"id": "evaluator:trial-replay", "role": "producer"},
            policy_epoch=record["envelope"]["policy_epoch"], created_at=now, invalidated_by=["plan_changed"],
        )
        for name in names for row in sorted((row for found in rows[name].values() for row in found), key=lambda item: (item.run, item.number))
    ]
    report = build(record, trial_plan, attempts, trials, summaries, now=now)
    return Replay(report, attempts, ledger, trials)


def _reconciled(runner: _Runner, trials: Mapping[str, Trial]) -> dict[str, list[_Row]]:
    """Routing's own count must agree with what really happened, attempt by attempt."""
    rows = {}
    for task, trial in trials.items():
        found = runner.rows.get(task, [])
        if (trial.attempts, trial.elapsed_ms, trial.cost_micros) != (
            len(found), sum(item.charged_ms for item in found), sum(item.charged_micros for item in found)
        ):
            raise ContractError("attempts_not_reconciled")
        if trial.state in _UNUSABLE:
            found = [*found[:-1], replace(found[-1], state=_UNUSABLE[trial.state])]
        rows[task] = found
    if sum(item.charged_micros for found in rows.values() for item in found) != runner.budget.charged():
        raise ContractError("cost_not_reconciled")
    return rows


def _cell(value: int | None) -> dict[str, Any]:
    """Known here means written down by someone. Nothing in a replay is ever measured."""
    return {"value": value, "basis": "missing" if value is None else "estimated"}


def _observed(
    ledger: Ledger, runner: _Runner, rows: Mapping[str, Sequence[_Row]], trials: Mapping[str, Trial],
    tasks: Mapping[str, Work], reviews: Mapping[str, Review], configuration: str | None, now: str,
) -> Record:
    """Report every attempt and review, then summarize what routing says took place."""
    metrics, planned, due = Metrics(ledger), [], []
    warm = False
    for task, trial in trials.items():
        run_id = runner.key(task)
        planned += [(run_id, number) for number in range(1, trial.attempts + 1)]
        for row in rows[task]:
            usage = dict.fromkeys(UNITS, _cell(None)) | {
                "peak_memory_bytes": _cell(row.peak_bytes), "input_tokens": _cell(row.input_tokens),
                "output_tokens": _cell(row.output_tokens), "cost_microunits": _cell(row.cost_micros),
            }
            payload = {
                "run": row.run, "attempt": row.number, "task_class": _CLASSES[tasks[task].category],
                "state": _METRIC_STATES[row.state], "inference_calls": _cell(row.calls), "usage": usage,
                "stages": {**dict.fromkeys(STAGES, _cell(None)), "inference": _cell(row.elapsed_ms)},
            }
            if configuration is not None:
                start = "unknown" if not row.calls else "warm" if warm else "cold"
                load, generation = runner.phases.get((row.run, row.number), (None, None))
                payload["serving"] = {
                    "configuration": configuration, "start": start,
                    "accelerator_memory_bytes": _cell(row.accelerator_bytes),
                    "load_milliseconds": _cell(load if start == "cold" else None), "generation_milliseconds": _cell(generation),
                }
                warm = warm or bool(row.calls)
            metrics.receive(METRIC, payload, now)
        if trial.state == "answered" and task in reviews:
            name = sha256(canonical({"review_of": run_id}))
            due.append((run_id, name))
            metrics.receive(REVIEW, {
                "run": run_id, "review": name, "decision": None,
                "seconds": _cell(reviews[task].seconds), "cost_microunits": _cell(reviews[task].cost_micros),
            }, now)
    # Nobody independent has looked at anything, so nothing can be confirmed.
    return summarize(
        ledger, planned, due=due, lost=metrics.dropped, confirm=lambda *_: False, now=now, name=f"replay:{runner.name}",
        configuration=configuration,
    )
