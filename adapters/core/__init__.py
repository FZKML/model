"""Read-only adapter for FZKML/fzkml CI (#25). See README.md."""

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record

from .projection import (
    Contract, expectation, load_contracts, read_sidecar, refuse_secrets, stale,
)
from .projection import project as _project

CONTRACTS = load_contracts(Path(__file__).with_name("contracts.json"))

# What the workflows do not publish as typed data today. Recommendations to their owners only.
GAPS = ("numeric_ids_not_published", "proof_ids_not_published", "test_ids_not_published")

__all__ = [
    "CONTRACTS", "GAPS", "Contract", "expectation", "load_contracts", "project", "read_sidecar",
    "refuse_secrets", "stale",
]


def project(run: Mapping[str, Any], jobs: Iterable[Mapping[str, Any]], **options: Any) -> Record:
    """Project one Core attempt."""
    contract = CONTRACTS.get(str(run.get("path")).split("@")[0])
    if contract is None:
        raise ContractError("unknown_workflow")
    return _project(run, jobs, contract, gaps=GAPS, **options)
