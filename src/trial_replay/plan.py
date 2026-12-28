"""Fix everything before the first attempt: tasks, arms, seed and equal limits."""

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256, verify
from gateway.adapters import ADAPTERS
from model_manifest import build_digest, component_digest, tokenizer_digest, weights_digest
from routing import plan
from scorecard import CATEGORIES, planning_protocol
from scorecard import practice, specialist

from .baseline import code_digest

PLAN = "trial_replay.plan"
BASELINE = "rules"
_NOTHING = sha256(b"fzkml.trial_replay: this arm has no such part\n")
# Names under .invalid can never belong to anyone (RFC 2606). A loopback address could be a running server.
_ADDRESS = re.compile(r"https?://(?:[a-z0-9-]+\.)+invalid(?::[0-9]{1,5})?")
_LIMITS = ("context_tokens", "max_output_tokens", "timeout_seconds")


@dataclass(frozen=True)
class Caps:
    """The same for every arm."""

    attempts: int
    task_ms: int
    peak_bytes: int
    arm_cost_micros: int


@dataclass(frozen=True)
class Route:
    """A written provider: which build it stands for, and the gateway profile it is called under."""

    id: str
    manifest: Record
    profile: Record


def pinned(record: Record) -> dict[str, str]:
    return {"id": record["envelope"]["subject"]["id"], "digest": record["envelope"]["digest"]}


@dataclass(frozen=True)
class Work:
    """What an arm gets to see of a task. The answer is not here."""

    id: str
    category: str
    prompt: str


def practice_task(name: str) -> Any:
    """Make a public task from its name. Nobody can hand in a text, so no other task can get in."""
    found = re.fullmatch(r"practice:([a-z_]+):(0|[1-9][0-9]{0,14})", name)
    if found and found[1] in CATEGORIES:
        return practice.make(found[1], int(found[2]))
    found = re.fullmatch(r"specialist:([a-z_]+):(0|[1-9][0-9]{0,14}):(0|[1-9][0-9]{0,2})(?::([a-z_]+))?", name)
    if found and found[1] in specialist.ALL_SLICES and found[4] in (None, *specialist.NOTES):
        return specialist.make(found[1], int(found[2]), int(found[3]), found[4])
    raise ContractError("not_a_practice_task")


def work_for(name: str) -> Work:
    made = practice_task(name)
    return Work(made.id, made.category, made.prompt)


def prompts_digest(tasks: Sequence[Work]) -> str:
    return sha256(canonical({task.id: sha256(task.prompt.encode()) for task in tasks}))


def compile_plan(
    routes: Sequence[Route], tasks: Sequence[str], *, seed: int, caps: Caps, created_at: str, policy_epoch: int,
    role: str = "generalist", min_pairs: int = 5,
) -> Record:
    """Refuses a live address, an unpinned build, unequal limits and any name that is not a public practice task."""
    names = [route.id for route in routes]
    if not names or len({*names, BASELINE}) != len(names) + 1 or len(set(tasks)) != len(tasks) or not tasks:
        raise ContractError("invalid_plan")
    work = [work_for(name) for name in sorted(tasks)]
    arms = [_arm(route) for route in sorted(routes, key=lambda item: item.id)]
    limits = {canonical({name: route.profile["payload"][name] for name in _LIMITS}) for route in routes}
    if len(limits) != 1:
        raise ContractError("limits_not_equal")
    record = seal(
        kind=PLAN, subject_id=f"trial_replay:{role}",
        payload={
            # Plans without a specialist case keep their earlier bytes.
            "schema_version": "1.1.0" if any(name.startswith("specialist:") for name in tasks) else "1.0.0", "synthetic": True, "eligible_for_promotion": False, "role": role,
            "baseline": {"id": BASELINE, "code": code_digest()}, "arms": arms,
            "tasks": sorted(tasks), "prompts": prompts_digest(work), "seed": seed,
            "caps": asdict(caps), "limits": {name: routes[0].profile["payload"][name] for name in _LIMITS},
            "min_pairs": min_pairs,
        },
        purpose="evaluation", actor={"id": "evaluator:trial-replay", "role": "producer"}, policy_epoch=policy_epoch,
        created_at=created_at,
        inputs=[reference(name, item) for route in routes for name, item in (("manifest", route.manifest), ("profile", route.profile))],
        invalidated_by=["component_changed", "protocol_changed"],
    )
    routing_plan(record)  # Refused now rather than after the first attempt.
    return record


def _arm(route: Route) -> dict[str, Any]:
    verify(route.manifest)
    verify(route.profile)
    if (route.manifest["envelope"]["kind"], route.profile["envelope"]["kind"]) != ("model.manifest", "inference.profile"):
        raise ContractError("wrong_record_kind")
    built, said = route.manifest["payload"], route.profile["payload"]
    if said["route"] != "local" or not _ADDRESS.fullmatch(said["destination"]):
        raise ContractError("live_endpoint")
    if said["backend"] not in ADAPTERS or ADAPTERS[said["backend"]].count_path is None:
        raise ContractError("token_count_unavailable")
    if said["template_digest"] is None or (said["manifest"], said["build_digest"], said["tokenizer_digest"]) != (
        pinned(route.manifest), build_digest(built), tokenizer_digest(built)
    ):
        raise ContractError("manifest_mismatch")
    scheme = built["quantization"]
    return {
        "id": route.id, "manifest": pinned(route.manifest), "profile": pinned(route.profile), "build": build_digest(built),
        "backend": said["backend"], "price": said["price"],
        "components": {
            "weights": weights_digest(built), "tokenizer": tokenizer_digest(built), "template": said["template_digest"],
            "engine": component_digest(built, ("runtime",)), "tools": sha256(canonical(said["tools"])),
            "quantization": f"{scheme['scheme']}, {scheme['bits']} bits" if scheme else "none",
        },
    }


def routing_plan(record: Record) -> Record:
    """The same trial in the words of #39. The rules arm has code where a model has weights."""
    verify(record)
    if record["envelope"]["kind"] != PLAN:
        raise ContractError("unknown_kind")
    rules = record["payload"]
    settings = {
        "prompt": rules["prompts"], "temperature_milli": 0, "seed": rules["seed"],
        "context_tokens": rules["limits"]["context_tokens"], "max_output_tokens": rules["limits"]["max_output_tokens"],
    }
    parts = dict.fromkeys(("tokenizer", "template", "engine", "tools"), _NOTHING)
    base = {"weights": rules["baseline"]["code"], **parts, "quantization": "none"}
    arms = [(rules["baseline"]["id"], base), *((arm["id"], arm["components"]) for arm in rules["arms"])]
    return plan(
        {
            "schema_version": "1.0.0", "role": rules["role"], "baseline": rules["baseline"]["id"],
            "arms": [
                {"id": name, "placement": "local", "mock": True, "components": components, "settings": settings}
                for name, components in arms
            ],
            "tasks": rules["tasks"], "protocol": sha256(canonical(planning_protocol())),
            "hardware": "None. Every reply is written.", "order_seed": rules["seed"], "budget": rules["caps"],
            "confidence_percent": 95, "min_pairs": rules["min_pairs"],
        },
        created_at=record["envelope"]["created_at"], policy_epoch=record["envelope"]["policy_epoch"],
    )
