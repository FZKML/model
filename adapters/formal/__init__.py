"""What a machine-checked result establishes for one build, and where it stops (#30)."""

from .judge import judge, seal_conclusion
from .obligations import portfolio, seal_portfolio, unresolved
from .readers import Reading, read

__all__ = ["Reading", "judge", "portfolio", "read", "seal_conclusion", "seal_portfolio", "unresolved"]
