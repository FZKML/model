"""Ten kinds of specialist work: who takes a request, what is tried first, and what is still to be compared (#39).

A specialist is a combination of tools, search and perhaps a model. It is not a model, and none is selected here.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, loads, reference, seal, sha256
from model_manifest import gaps
from scorecard import CATEGORIES, planning_protocol
from scorecard.practice import make
from scorecard.specialist_tasks import PRACTISES

from .matrix import ROLES, Choice, route
from .portfolio import CAPABILITIES, ROOT, assess, weights_bytes

SELECTION = "routing.selection"
EVALUATION = "routing.evaluation"
SPECIALISTS = (
    "rust_engineering", "cryptographic_engineering", "zero_knowledge_research", "federated_learning_research",
    "secure_aggregation", "privacy_security_review", "formal_methods", "systems_engineering", "documentation_retrieval",
    "regression_diagnosis",
)
# In the order in which they are added to a comparison. Fine-tuning changes a model, so it is never an arm of its own here.
PARTS = ("deterministic_tools", "retrieval", "foundation_model", "classifier")
_STAGES = ("compare", "later", "no")


@dataclass(frozen=True)
class Dispatch:
    """Where one request goes. ``choice.arm`` is None as long as no model is accepted, and the tools still run."""

    specialist: str
    parts: tuple[str, ...]
    choice: Choice
    settled_by: str
    person_decides: bool


def specialists() -> dict[str, Any]:
    value: dict[str, Any] = loads((ROOT / "specialists.json").read_bytes())
    return value


def check(book: Mapping[str, Any]) -> None:
    """Refuse a book that leaves work unowned, trusts a model to settle something, or plans to tune one now."""
    if book["status"] != "PROPOSAL":
        raise ContractError("not_a_proposal")
    rows = book["specialists"]
    if tuple(item["id"] for item in rows) != SPECIALISTS:
        raise ContractError("specialists_not_covered")
    work = [name for item in rows for name in item["work"]]
    if len(set(work)) != len(work) or not all(item["work"] for item in rows):
        raise ContractError("ambiguous_work")
    for item in rows:
        if item["role"] not in ROLES or not item["capabilities"] or set(item["capabilities"]) - set(CAPABILITIES):
            raise ContractError("unknown_scope")
        if not item["practice"] or set(item["practice"]) - {*CATEGORIES, *PRACTISES}:
            raise ContractError("unknown_practice")
        stages = {name: part["stage"] for name, part in item["approach"].items()}
        if set(stages) != {*PARTS, "fine_tuning"} or set(stages.values()) - set(_STAGES):
            raise ContractError("approach_incomplete")
        # Nobody could say what a model or a search adds without the plain tools next to it.
        if stages["deterministic_tools"] != "compare" or len(arms(item)) < 2:
            raise ContractError("no_baseline")
        if stages["fine_tuning"] == "compare":
            raise ContractError("tuning_not_approved")
        if not item["settled_by"] or not item["not_covered"]:
            raise ContractError("limits_missing")


def arms(item: Mapping[str, Any]) -> list[list[str]]:
    """Each arm adds one part to the one before, so that a difference has one cause."""
    used = [name for name in PARTS if item["approach"][name]["stage"] == "compare"]
    return [used[:number] for number in range(1, len(used) + 1)]


def dispatch(book: Mapping[str, Any], work: str, matrix: Record, **options: Any) -> Dispatch:
    """Take a declared kind of work to its specialist. ``options`` go to ``routing.route``.

    The kind is a field that the caller sets. It is never read out of a prompt, because text there is data.
    """
    check(book)
    item = next((item for item in book["specialists"] if work in item["work"]), None)
    if item is None:
        raise ContractError("unknown_work")
    choice = route(matrix, item["role"], **options)
    wanted = arms(item)[-1]
    # An embedding model is part of the search. Without it the search is lexical, so it stays.
    parts = tuple(name for name in wanted if name != "foundation_model" or choice.arm is not None)
    return Dispatch(item["id"], parts, choice, item["settled_by"], item["person_decides"])


def _digest(value: Any) -> str:
    return sha256(canonical(value))


def _seal(kind: str, payload: dict[str, Any], created_at: str, policy_epoch: int, inputs: list[dict[str, str]]) -> Record:
    return seal(
        kind=kind, subject_id=kind.replace(".", ":"), payload={"schema_version": "1.0.0", **payload}, purpose="evaluation",
        actor={"id": "evaluator:routing", "role": "producer"}, policy_epoch=policy_epoch, created_at=created_at, inputs=inputs,
        outcome="NO_DECISION", reasons=["acceptance_not_obtained", "no_real_model_evaluated"],
        invalidated_by=["candidate_changed", "protocol_changed"],
    )


def selection(
    book: Mapping[str, Any], portfolio: Mapping[str, Any], records: Mapping[str, Record], *, created_at: str, policy_epoch: int,
) -> Record:
    """Per specialist: the recorded candidates that fit its role, their size, and everything that blocks them."""
    check(book)
    assess(portfolio, records)
    rows, used = [], set()
    for item in book["specialists"]:
        names = [name for name in sorted(portfolio["models"]) if item["role"] in portfolio["models"][name]["roles"]]
        used |= set(names)
        rows.append({
            "id": item["id"], "role": item["role"],
            "candidates": [{
                "model": name, "record": records[name]["envelope"]["digest"], "revision": records[name]["payload"]["source"]["revision"],
                "weights_bytes": {f"bits_{bits}": weights_bytes(records[name], bits) for bits in (4, 8, 16)},
                "blocked": gaps(records[name]),
            } for name in names],
            "missing": sorted({*([] if names else [f"no_candidate_{item['role']}"]), "no_protected_benchmark"}),
        })
    return _seal(
        SELECTION, {"selected": None, "book": _digest(book), "portfolio": _digest(portfolio), "specialists": rows},
        created_at, policy_epoch, [reference("candidate", records[name]) for name in sorted(used)],
    )


def evaluation(book: Mapping[str, Any], *, seed: int, tasks: int, created_at: str, policy_epoch: int) -> Record:
    """Per specialist: the arms to compare, and exact public tasks to rehearse with. Every arm gets the same tasks."""
    check(book)
    if tasks < 1:
        raise ContractError("no_tasks")
    kinds = sorted({kind for item in book["specialists"] for kind in item["practice"]})
    roots = {
        kind: _digest([[task.id, sha256(task.prompt.encode())] for task in (make(kind, seed + number) for number in range(tasks))])
        for kind in kinds
    }
    return _seal(EVALUATION, {
        "eligible_for_promotion": False, "independent_acceptance": "NOT_OBTAINED", "book": _digest(book),
        "protocol": _digest(planning_protocol()),
        "specialists": [{
            "id": item["id"], "role": item["role"],
            "arms": [{"id": "+".join(parts), "components": parts} for parts in arms(item)],
            "practice": [
                {"kind": kind, "category": PRACTISES.get(kind, kind), "tasks": tasks, "root": roots[kind]} for kind in item["practice"]
            ],
            "protected": "NOT_AVAILABLE", "settled_by": item["settled_by"], "person_decides": item["person_decides"],
            "not_covered": item["not_covered"],
        } for item in book["specialists"]],
    }, created_at, policy_epoch, [])
