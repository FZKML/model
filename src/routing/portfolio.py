"""Which candidate might serve which capability, and what still blocks each one (#39).

A portfolio is a list of proposals. Nothing here can approve, fetch or route to a model.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, load, loads
from model_manifest import gaps
from scorecard import CATEGORIES

from .matrix import ROLES

ROOT = Path(__file__).resolve().parents[2] / "docs" / "models"
CAPABILITIES = (
    "engineering_reasoning", "rust_systems", "python_scientific", "federated_learning_research",
    "mathematical_reasoning", "formal_methods", "repository_comprehension", "literature_retrieval",
    "embedding_reranking", "test_generation_repair", "evidence_review",
)


def proposal() -> dict[str, Any]:
    value: dict[str, Any] = loads((ROOT / "portfolio.json").read_bytes())
    return value


def candidates() -> dict[str, Record]:
    """The recorded candidates by file name. Each is a publisher's claim about one exact revision."""
    return {path.stem: load(path.read_bytes()) for path in sorted((ROOT / "candidates").glob("*.json"))}


def assess(portfolio: Mapping[str, Any], records: Mapping[str, Record]) -> list[dict[str, Any]]:
    """For each capability: what blocks each model named for it, and what the portfolio itself lacks.

    Raises if the portfolio is contradictory. There is no state for "ready", because only a manifest (#11), a
    trial (#39) and a verdict (#24) together can make one.
    """
    if portfolio["status"] != "PROPOSAL" or portfolio["default_route"] is not None:
        raise ContractError("not_a_proposal")
    if [item["id"] for item in portfolio["capabilities"]] != list(CAPABILITIES):
        raise ContractError("capabilities_not_covered")
    models = portfolio["models"]
    if not {*models, *portfolio["runtimes"]} <= records.keys():
        raise ContractError("unknown_candidate")
    rows = []
    for item in portfolio["capabilities"]:
        roles, category = set(item["roles"]), item["category"]
        if not roles or not roles <= set(ROLES) or category not in (None, *CATEGORIES):
            raise ContractError("unknown_scope")
        filled: set[str] = set()
        for name in item["models"]:
            if name not in models:
                raise ContractError("unknown_candidate")
            fits = roles & set(models[name]["roles"])
            if not fits:
                raise ContractError("candidate_does_not_fit")
            filled |= fits
        missing = {f"no_candidate_{role}" for role in roles - filled}
        if category is None:
            missing.add("no_benchmark_category")
        if item["baseline"] is None:
            missing.add("no_baseline")
        rows.append({
            "capability": item["id"], "missing": sorted(missing),
            "blocked": {name: gaps(records[name]) for name in item["models"]},
        })
    return rows


def weights_bytes(record: Record, bits: int) -> int:
    """Memory for the weights alone at ``bits`` per parameter, rounded up. An estimate, never a measurement.

    Context, activations and the engine come on top. A real quantized file also stores scales, and keeps some
    layers at a higher precision.
    """
    parameters = record["payload"]["parameters"]
    if parameters is None or bits < 1:
        raise ContractError("size_unknown")
    return -(-int(parameters) * bits // 8)
