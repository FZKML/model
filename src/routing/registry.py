"""Map explicitly declared task capabilities to the existing specialist portfolio."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from fzkml_common import ContractError, Record

from .eligibility import Eligibility
from .matrix import route
from .specialists import arms, check

# Work is selected by a structured request after the caller has checked its purpose and permissions.
# This table points to the existing book rather than maintaining a second set of candidate or tool definitions.
CAPABILITY_SPECIALISTS = {
    "federated_learning": "federated_learning_research",
    "cryptography": "cryptographic_engineering",
    "zero_knowledge": "zero_knowledge_research",
    "rust_engineering": "rust_engineering",
    "fzkml_os": "systems_engineering",
    "mathematics": "formal_methods",
    "scientific_research": "documentation_retrieval",
    "software_debugging": "regression_diagnosis",
    "architecture": "systems_engineering",
    "independent_verification": "privacy_security_review",
}


@dataclass(frozen=True)
class Decision:
    kind: str
    reason: str
    arm: str | None = None
    human_review_required: bool = False


def registry(book: Mapping[str, Any], portfolio: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Read candidate nominations, tool baselines, retrieval, test requirements and escalation for each capability."""
    check(book)
    specialists = {row["id"]: row for row in book["specialists"]}
    result = {}
    for capability, key in CAPABILITY_SPECIALISTS.items():
        row = specialists[key]
        result[capability] = {
            "specialist": key, "role": row["role"], "work": tuple(row["work"]),
            "candidates": tuple(sorted(name for name, model in portfolio["models"].items() if row["role"] in model["roles"])),
            "tools": row["approach"]["deterministic_tools"]["why"],
            "retrieval": row["approach"]["retrieval"]["why"],
            "evaluation": tuple(row["practice"]), "escalation": row["settled_by"],
            "limits": tuple(row["not_covered"]), "human_review_required": row["person_decides"] or capability == "independent_verification",
            "model_proposed": "foundation_model" in arms(row)[-1],
        }
    return result


def decide(
    book: Mapping[str, Any], portfolio: Mapping[str, Any], capability: str, record: Record, *,
    eligibility: Eligibility, allowed: frozenset[str] = frozenset(), tools_ready: bool = False, **options: Any,
) -> Decision:
    """Recommend a route for an authorized task. This function never dispatches, approves, or exports anything.

    ``allowed`` comes from the same authorized request scope, and must be empty when that scope is unknown.
    ``tools_ready`` means an applicable deterministic tool and its authorized inputs are present.
    """
    entries = registry(book, portfolio)
    spec = entries.get(capability)
    if spec is None or not eligibility.limits.capabilities <= CAPABILITY_SPECIALISTS.keys():
        return Decision("abstain", "unsupported_task")
    if not isinstance(allowed, frozenset) or allowed - {"local_model", "retrieval_only", "deterministic_tool", "supervised_specialist"}:
        raise ContractError("invalid_route_scope")
    needed = replace(eligibility.limits, capabilities=eligibility.limits.capabilities | {capability})
    review = any(entries[name]["human_review_required"] for name in needed.capabilities)
    reason = "local_model_not_available"
    if "local_model" in allowed and spec["model_proposed"] and not review:
        choice = route(record, spec["role"], eligibility=replace(eligibility, limits=needed), **options)
        if choice.arm is not None:
            return Decision("local_model", choice.reason, choice.arm)
        reason = choice.reason
    # Tools and retrieval cover one capability at a time under this decision. Unresolved multi-capability work
    # and requests needing independent judgment may be handed to the same authorized supervisor.
    if len(needed.capabilities) == 1:
        if "deterministic_tool" in allowed and tools_ready is True:
            return Decision("deterministic_tool", reason, human_review_required=review)
        if "retrieval_only" in allowed and needed.evidence_available is True:
            return Decision("retrieval_only", reason, human_review_required=review)
    if "supervised_specialist" in allowed:
        return Decision("supervised_specialist", reason, human_review_required=True)
    return Decision("abstain", reason if allowed else "no_authorized_route", human_review_required=review)
