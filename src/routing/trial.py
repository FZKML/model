"""Run every arm on the same tasks, with pinned components and one budget. Mock providers only."""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, seal, sha256, verify

PLAN = "routing.plan"


@dataclass(frozen=True)
class Reply:
    """What a mock returns. A real adapter must have these measured from outside (#19, #20)."""

    output: str
    elapsed_ms: int
    peak_bytes: int
    cost_micros: int = 0
    tool_calls: int = 0
    tool_calls_valid: int = 0
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    peak_accelerator_bytes: int | None = None
    """Memory of a separate graphics card. None where there is none, or where nobody measured it."""


@dataclass(frozen=True)
class Unavailable:
    """The call failed. It still took time and may still have cost money."""

    elapsed_ms: int = 0
    cost_micros: int = 0


@dataclass
class MockProvider:
    """Plays back a script, one entry per attempt. It has no way to reach a model."""

    components: dict[str, str]
    script: Mapping[str, Sequence[Reply | Unavailable]]
    seen: list[tuple[str, str]]
    """Every (task, prompt) it was given, in order."""

    def generate(self, task: str, prompt: str) -> Reply | Unavailable:
        attempt = sum(name == task for name, _ in self.seen)
        self.seen.append((task, prompt))
        entries = self.script.get(task, ())
        return entries[attempt] if attempt < len(entries) else Unavailable()


@dataclass(frozen=True)
class Trial:
    state: str
    """answered, timed_out, over_memory, over_budget, unavailable, not_exported or not_run (the money ran out)."""
    output: str | None = None
    attempts: int = 0
    elapsed_ms: int = 0
    peak_bytes: int = 0
    cost_micros: int = 0
    tool_calls: int = 0
    tool_calls_valid: int = 0
    cold: bool = False
    failed_attempts: int = 0
    """Attempts that gave nothing back. An answer that came too late is not one of them."""
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    peak_accelerator_bytes: int | None = None


Trials = dict[str, dict[str, Trial]]
"""Arm, then task."""


def components_digest(arm: Mapping[str, Any]) -> str:
    """Changing a component or a setting makes a different arm."""
    return sha256(canonical({"components": arm["components"], "settings": arm["settings"]}))


def matched(payload: Mapping[str, Any]) -> None:
    names = [arm["id"] for arm in payload["arms"]]
    if len(set(names)) != len(names) or payload["baseline"] not in names:
        raise ContractError("invalid_plan")
    if len({canonical(arm["settings"]) for arm in payload["arms"]}) != 1:
        raise ContractError("arms_not_matched")


def plan(payload: dict[str, Any], *, created_at: str, policy_epoch: int) -> Record:
    record = seal(
        kind=PLAN, subject_id=f"routing:{payload['role']}", payload=payload, purpose="evaluation",
        actor={"id": "evaluator:routing", "role": "eval_custodian"}, policy_epoch=policy_epoch,
        created_at=created_at, invalidated_by=["component_changed", "protocol_changed"],
    )
    matched(record["payload"])
    return record


def _order(names: Sequence[str], seed: int) -> list[str]:
    return sorted(names, key=lambda name: hashlib.sha256(f"{seed}:{name}".encode()).digest())


def run(
    record: Record, providers: Mapping[str, MockProvider], prompts: Mapping[str, str], *,
    exportable: frozenset[str] = frozenset(),
) -> Trials:
    """Give every arm every task. Arms take turns going first.

    A hosted arm sees only tasks listed in ``exportable``. The others count against it.
    """
    verify(record)
    if record["envelope"]["kind"] != PLAN:
        raise ContractError("unknown_kind")
    rules = record["payload"]
    matched(rules)
    if set(prompts) != set(rules["tasks"]) or set(providers) != {arm["id"] for arm in rules["arms"]}:
        raise ContractError("plan_mismatch")
    for arm in rules["arms"]:
        # The exact type: a subclass could call a real model.
        if type(providers[arm["id"]]) is not MockProvider or not arm["mock"]:
            raise ContractError("provider_not_approved")
    arms = _order([arm["id"] for arm in rules["arms"]], rules["order_seed"])
    pinned = {arm["id"]: arm for arm in rules["arms"]}
    done = {name: dict[str, Trial]() for name in arms}
    for turn, task in enumerate(_order(rules["tasks"], rules["order_seed"])):
        shift = turn % len(arms)
        for name in arms[shift:] + arms[:shift]:
            if pinned[name]["placement"] == "hosted" and task not in exportable:
                done[name][task] = Trial("not_exported")
                continue
            done[name][task] = _attempt(pinned[name], providers[name], task, prompts[task], rules["budget"], done[name])
    return done


def _attempt(
    arm: Mapping[str, Any], provider: MockProvider, task: str, prompt: str, budget: Mapping[str, int],
    before: Mapping[str, Trial],
) -> Trial:
    spent = sum(item.cost_micros for item in before.values())
    cold = not any(item.attempts for item in before.values())
    elapsed = cost = attempts = 0
    while attempts < budget["attempts"] and elapsed < budget["task_ms"]:
        if spent + cost >= budget["arm_cost_micros"] and (arm["placement"] == "hosted" or spent + cost):
            return Trial("not_run" if not attempts else "unavailable", None, attempts, elapsed, 0, cost, cold=cold, failed_attempts=attempts)
        if provider.components != arm["components"]:
            raise ContractError("component_mismatch")
        reply = provider.generate(task, prompt)
        attempts += 1
        elapsed += reply.elapsed_ms
        cost += reply.cost_micros
        if isinstance(reply, Unavailable):
            continue
        # A late or oversized answer is not an answer, but what it used still counts.
        state = "answered"
        if elapsed > budget["task_ms"]:
            state = "timed_out"
        elif spent + cost > budget["arm_cost_micros"]:
            state = "over_budget"
        elif reply.peak_bytes > budget["peak_bytes"]:
            state = "over_memory"
        return Trial(
            state, reply.output if state == "answered" else None, attempts, elapsed, reply.peak_bytes, cost,
            reply.tool_calls, reply.tool_calls_valid, cold, attempts - 1,
            reply.prompt_tokens, reply.output_tokens, reply.peak_accelerator_bytes,
        )
    return Trial("unavailable", None, attempts, elapsed, 0, cost, cold=cold, failed_attempts=attempts)
