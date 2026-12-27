"""Rules for a scope that need no state."""

from typing import Any

from fzkml_common import ContractError
from source_identity.paths import check_members, member_path

WHOLE = "."
UNITS = ("actions", "cpu_seconds", "tokens", "output_bytes", "cost_microunits")

_READ = {"read_files", "search_index", "request_inference", "run_worker"}
_OPERATIONS = {
    ("specialist", "read"): _READ,
    ("specialist", "write"): _READ | {"propose_patch"},
    ("review_agent", "read"): _READ | {"record_finding"},
    ("evaluation_agent", "read"): _READ | {"record_finding"},
}
ROLES = frozenset(role for role, _ in _OPERATIONS)


def covers(scope: str, path: str) -> bool:
    """Exact and case-sensitive, because this gives permission."""
    return scope == WHOLE or path == scope or path.startswith(scope + "/")


def overlap(left: str, right: str) -> bool:
    """True if two scopes could name the same file on any file system.

    Ignores case and Unicode form, because this only takes permission away.
    """
    if WHOLE in (left, right):
        return True
    try:
        check_members((left, right))
    except ContractError:
        return True
    return False


def normal(path: str) -> str:
    try:
        return member_path(path)
    except ContractError:
        raise ContractError("path_escape") from None


def check(scope: dict[str, Any]) -> None:
    """Refuse a scope that no approval could make acceptable."""
    allowed = _OPERATIONS.get((scope["role"], scope["mode"]))
    if allowed is None:
        raise ContractError("role_cannot_write")
    if not set(scope["operations"]) <= allowed:
        raise ContractError("operation_not_allowed")
    if ("run_worker" in scope["operations"]) != (scope["worker_profile"] is not None):
        raise ContractError("worker_profile_mismatch")
    if "per_run" in scope and "run_worker" not in scope["operations"]:
        raise ContractError("worker_profile_mismatch")
    for path in scope["paths"]:
        if path != WHOLE:
            normal(path)
        elif scope["mode"] == "write":
            raise ContractError("scope_too_wide")


def check_child(child: dict[str, Any], parent: dict[str, Any]) -> None:
    """A child can only be narrower than its parent."""
    inside = (
        child["task"] == parent["task"]
        and child["repository"] == parent["repository"]
        and child["base_sha"] == parent["base_sha"]
        and (child["mode"] == "read" or parent["mode"] == "write")
        and set(child["operations"]) <= set(parent["operations"])
        and child["worker_profile"] in (None, parent["worker_profile"])
        and _per_run_inside(child, parent)
        and child["expires_at"] <= parent["expires_at"]
        and all(any(covers(scope, path) for scope in parent["paths"]) for path in child["paths"])
    )
    if not inside:
        raise ContractError("exceeds_parent")


def _per_run_inside(child: dict[str, Any], parent: dict[str, Any]) -> bool:
    if "per_run" not in parent or "run_worker" not in child["operations"]:
        return True
    limits = child.get("per_run")
    return limits is not None and all(limits[name] <= value for name, value in parent["per_run"].items())
