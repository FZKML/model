"""Evaluator-only custody of tasks and answers (#37)."""

from .author import DEVELOPMENT, Task, read_tasks, screen
from .custody import ACCESS, CHANNELS, Custody
from .regression import REGRESSION, regression
from .similarity import near_duplicate, similarity

__all__ = [
    "ACCESS", "CHANNELS", "DEVELOPMENT", "REGRESSION", "Custody", "Task", "near_duplicate", "read_tasks",
    "regression", "screen", "similarity",
]
