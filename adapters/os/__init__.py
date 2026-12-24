"""Read-only adapter for FZKML/fzkml-os CI (#25). See ../core/README.md."""

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from adapters.core.projection import load_contracts
from adapters.core.projection import project as _project
from fzkml_common import ContractError, Record

CONTRACTS = load_contracts(Path(__file__).with_name("contracts.json"))

GAPS = ("firmware_not_published", "lane_plan_not_published", "milestones_not_published",
        "payload_class_not_published")

__all__ = ["CONTRACTS", "GAPS", "project"]


def project(run: Mapping[str, Any], jobs: Iterable[Mapping[str, Any]], **options: Any) -> Record:
    """Project one OS attempt. Pass ``lanes`` when the classifier's plan was recomputed."""
    contract = CONTRACTS.get(str(run.get("path")).split("@")[0])
    if contract is None:
        raise ContractError("unknown_workflow")
    return _project(run, jobs, contract, gaps=GAPS, **options)
