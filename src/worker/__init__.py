"""Interface and lifecycle of a disposable worker, with a mock backend only (#21)."""

from .config import ENVIRONMENT, plan, profiles, verify_started
from .runner import Backend, Exit, Outcome, Runner
from .workspace import Workspaces

__all__ = [
    "ENVIRONMENT", "Backend", "Exit", "Outcome", "Runner", "Workspaces", "plan", "profiles",
    "verify_started",
]
