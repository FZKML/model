"""Matched model comparisons and routing that abstains by default (#39). No network, no real model."""

from .compare import compare
from .matrix import REVERT_WHEN, ROLES, Choice, Offer, matrix, route
from .search import Question, Search, grade, lexical, mock_embedding, mock_reranker, provider, rules, search
from .trial import MockProvider, Reply, Trial, Unavailable, components_digest, plan, run

__all__ = [
    "REVERT_WHEN", "ROLES", "Choice", "MockProvider", "Offer", "Question", "Reply", "Search", "Trial",
    "Unavailable", "compare", "components_digest", "grade", "lexical", "matrix", "mock_embedding", "mock_reranker",
    "plan", "provider", "route", "rules", "run", "search",
]
