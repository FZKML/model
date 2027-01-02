"""Dry-run reconciliation against the authoritative register (#4). Writes nothing outside memory."""

from .confirmation import Confirmed, confirm, layout_digest
from .keys import reconcile_keys
from .plan import check_profile, plan, report
from .reader import BoundPage, ReadLimits, RegisterReader, read_confirmed_register
from .rehearsal import Rehearsal
from .retraction import retraction, retraction_report
from .snapshot import Register, SheetPage, compare_layout, read_register

__all__ = [
    "BoundPage", "Confirmed", "ReadLimits", "Register", "RegisterReader", "Rehearsal", "SheetPage", "check_profile", "compare_layout", "confirm",
    "layout_digest", "plan", "read_confirmed_register", "read_register", "reconcile_keys", "report", "retraction",
    "retraction_report",
]
