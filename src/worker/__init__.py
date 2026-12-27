"""Interface and lifecycle of a disposable worker, with a mock backend only (#21)."""

from .config import ENVIRONMENT, plan, profiles, verify_started
from .containment import check_containment
from .runner import Backend, Destroyed, Exit, Outcome, Runner, Started
from .workspace import Workspaces

__all__ = [
    "ENVIRONMENT", "Backend", "Destroyed", "Exit", "Outcome", "Runner", "Started", "Workspaces",
    "check_containment", "plan", "profiles", "verify_started",
]
