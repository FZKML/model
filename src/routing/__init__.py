"""Matched model comparisons and routing that abstains by default (#39). No network, no real model."""

from .compare import compare
from .matrix import REVERT_WHEN, ROLES, Choice, Offer, matrix, route
from .trial import MockProvider, Reply, Trial, Unavailable, components_digest, plan, run

__all__ = [
    "REVERT_WHEN", "ROLES", "Choice", "MockProvider", "Offer", "Reply", "Trial", "Unavailable",
    "compare", "components_digest", "matrix", "plan", "route", "run",
]
