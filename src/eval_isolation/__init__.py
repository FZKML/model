"""Evaluator-only custody of tasks and answers (#37)."""

from .custody import ACCESS, CHANNELS, Custody, Task
from .similarity import near_duplicate, similarity

__all__ = ["ACCESS", "CHANNELS", "Custody", "Task", "near_duplicate", "similarity"]
