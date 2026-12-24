"""Dry-run reconciliation against the authoritative register (#4). Writes nothing outside memory."""

from .plan import Register, check_profile, plan, report
from .rehearsal import Rehearsal

__all__ = ["Register", "Rehearsal", "check_profile", "plan", "report"]
