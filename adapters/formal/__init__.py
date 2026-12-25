"""What a machine-checked result establishes for one build, and where it stops (#30)."""

from .judge import judge, seal_conclusion
from .readers import Reading, read

__all__ = ["Reading", "judge", "read", "seal_conclusion"]
