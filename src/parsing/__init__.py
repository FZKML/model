"""Bounded, attributable text from documents and archives, or a quarantine receipt (#12)."""

from .limits import CEILINGS, Meter
from .output import check_document
from .parsers import IMPLEMENTATION, PARSERS
from .service import Outcome, Parsing, Placement, worker_job

__all__ = [
    "CEILINGS", "IMPLEMENTATION", "PARSERS", "Meter", "Outcome", "Parsing", "Placement",
    "check_document", "worker_job",
]
