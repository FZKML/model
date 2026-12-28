"""A plan for a change, written while only reading (#23). It permits nothing."""

from collections.abc import Sequence
from typing import Any

from broker import Broker
from broker.scope import covers, normal
from fzkml_common import ContractError, Record, seal

from .protected import is_protected
from .tests_changed import is_test
from .worktree import Change, is_dependency

PLAN = "repair.plan"
# What has to be shown for each kind of work. The planner cannot leave any of it out.
VALIDATION = {
    "repair": ("failure_reproduced", "failure_gone", "no_regression"),
    "feature": ("new_tests_pass", "no_regression"),
    "refactor": ("same_tests_unchanged", "no_regression"),
    "documentation": ("no_code_changed",),
    "dependency_update": ("no_regression", "source_identified", "licence_reviewed"),
}


def is_documentation(path: str) -> bool:
    # The text files of CMake are programs.
    text = path.lower().endswith((".md", ".rst", ".txt")) and not path.lower().endswith("cmakelists.txt")
    return text and not is_dependency(path) and not is_test(path)


def _check_kind(kind: str, steps: Sequence[dict[str, Any]]) -> None:
    if kind not in VALIDATION:
        raise ContractError("schema_violation")
    paths = [step["path"] for step in steps]
    fits = {
        "repair": True,
        # Without a new or extended test nothing would show that the feature exists.
        "feature": any(is_test(step["path"]) and step["change"] != "deleted" for step in steps),
        "refactor": not any(is_test(path) or is_dependency(path) for path in paths),
        "documentation": all(map(is_documentation, paths)),
        "dependency_update": all(map(is_dependency, paths)),
    }
    if not fits[kind]:
        raise ContractError("plan_does_not_fit_kind")


def make_plan(
    broker: Broker, lease_id: str, *, kind: str, goal: str, steps: Sequence[dict[str, Any]],
    protected: Sequence[str] = (), now: str,
) -> Record:
    """Record what an agent with a read-only lease intends. Each step is ``path``, ``change`` and ``why``.

    ``goal`` and ``why`` are kept as text for people and decide nothing.
    """
    broker.store.refuse_nested()
    lease = broker.require_live(lease_id, now)
    if lease["mode"] != "read" or "read_files" not in lease["operations"]:
        raise ContractError("operation_not_allowed")
    if broker.heads(lease["repository"]) != lease["base_sha"]:
        raise ContractError("stale_base")
    ordered = sorted(steps, key=lambda step: str(step["path"]))
    paths = [normal(step["path"]) for step in ordered]
    if not paths or len(set(paths)) != len(paths):
        raise ContractError("schema_violation")
    if not all(any(covers(scope, path) for scope in lease["paths"]) for path in paths):
        raise ContractError("path_escape")
    _check_kind(kind, ordered)
    needs = {
        "protected_path_review": any(is_protected(path, tuple(protected)) for path in paths),
        "test_change_review": any(is_test(step["path"]) and step["change"] != "added" for step in ordered),
        "dependency_review": any(map(is_dependency, paths)),
    }
    subject = f"repair:plan:{lease_id.rsplit(':', 1)[1]}"
    record = seal(
        kind=PLAN, subject_id=subject,
        payload={
            "schema_version": "1.0.0", "task": lease["task"], "lease": lease_id, "agent": lease["agent"],
            "repository": lease["repository"], "base_sha": lease["base_sha"], "kind": kind, "goal": goal,
            "steps": [dict(step) for step in ordered], "validation": list(VALIDATION[kind]),
            "needs": sorted(name for name, needed in needs.items() if needed),
        },
        purpose="evidence", actor={"id": "execution:patches", "role": "producer"}, policy_epoch=broker.store.epoch,
        created_at=now, invalidated_by=["base_changed"], previous=broker.store.records.head(PLAN, subject),
    )
    broker.store.records.append(record)
    return record


def check_plan(plan: Record, change: Change, about: dict[str, Any]) -> None:
    """Refuse a change that is not the one this plan describes. ``about`` is the lease or the proposal."""
    payload = plan["payload"]
    if plan["envelope"]["kind"] != PLAN:
        raise ContractError("wrong_record_kind")
    if any(payload[name] != about[name] for name in ("task", "repository", "base_sha")):
        raise ContractError("plan_mismatch")
    planned = {(step["path"], step["change"]) for step in payload["steps"]}
    made = {(item.path, item.change) for item in change.files}
    if made - planned:
        raise ContractError("outside_plan")
    if planned - made:
        raise ContractError("plan_incomplete")
