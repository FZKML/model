"""Mock arms and toy tasks. No model stands behind any of them."""

from typing import Any

from fzkml_common import reference

from routing import MockProvider, Reply, plan, run
from support import copy, digest, reseal
from test_scorecard import item
from trust_support import T0

TASKS = [f"r{number:02}" for number in range(10)]
PROMPTS = {task: f"toy prompt {task}" for task in TASKS}


def arm(name: str, place: str = "local", **changes: Any) -> dict[str, Any]:
    parts = {key: digest(value) for key, value in zip(("weights", "tokenizer", "template", "engine", "tools"), "12345", strict=True)}
    return {
        "id": name, "placement": place, "mock": True,
        "components": {**parts, "weights": digest({"base": "1", "cand": "6"}.get(name, "7")), "quantization": "none"},
        "settings": {"prompt": digest("8"), "temperature_milli": 0, "seed": 1, "context_tokens": 4096, "max_output_tokens": 512},
        **changes,
    }


def payload(*arms: Any, **changes: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0", "role": "coding", "baseline": "base", "arms": list(arms) or [arm("base"), arm("cand")],
        "tasks": TASKS, "protocol": digest("9"), "hardware": "mock", "order_seed": 7,
        "budget": {"attempts": 2, "task_ms": 1000, "peak_bytes": 1000, "arm_cost_micros": 1000},
        "confidence_percent": 95, "min_pairs": 5, **changes,
    }


def sealed(*arms: Any, **changes: Any) -> Any:
    return plan(payload(*arms, **changes), created_at=T0, policy_epoch=0)


def provider(record: Any, name: str, script: dict[str, Any] | None = None, **reply: Any) -> MockProvider:
    pinned = next(item for item in record["payload"]["arms"] if item["id"] == name)
    usual = Reply(**{"output": "patch", "elapsed_ms": 100, "peak_bytes": 500, "cost_micros": 5, "tool_calls": 2, "tool_calls_valid": 2, **reply})
    return MockProvider(copy(pinned["components"]), {**{task: [usual] for task in TASKS}, **(script or {})}, [])


def trials(record: Any, scripts: dict[str, dict[str, Any]] | None = None, **options: Any) -> Any:
    names = [item["id"] for item in record["payload"]["arms"]]
    return run(record, {name: provider(record, name, (scripts or {}).get(name)) for name in names}, PROMPTS, **options)


def invented_offer(record: Any, result: Any) -> tuple[Any, Any]:
    """Produce sealed inputs to exercise eligibility without running an operational model."""
    plan_copy = copy(record)
    plan_copy["payload"]["hardware"] = digest("9")
    for row in plan_copy["payload"]["arms"]:
        row["mock"] = False
    plan_copy = reseal(plan_copy)
    outcome = copy(result)
    outcome["payload"].update(mock=False, plan=plan_copy["envelope"]["digest"])
    outcome["envelope"]["inputs"] = [reference("plan", plan_copy)]
    return plan_copy, reseal(outcome)


def grades(done: Any, right: dict[str, int], **changes: Any) -> Any:
    """The first ``right[arm]`` tasks are correct. Unanswered tasks have no grade."""
    return {
        name: {
            task: (item(accepted=True, regression=False, **changes) if number < right[name] else item("incorrect"))
            if done[name][task].state == "answered" else None
            for number, task in enumerate(TASKS)
        }
        for name in done
    }
