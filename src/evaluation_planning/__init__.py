"""What a planned evaluation could show, and which thresholds nobody has accepted yet (#172)."""

from .binding import bind
from .compare import account, interval, paired, paired_sample
from .decision import ArmEvidence, decide
from .observed import evaluate
from .planner import allocate, assess, capability_families, collapse, formal_proposal, sizes, stages, thresholds

__all__ = [
    "ArmEvidence", "decide", "account", "allocate", "assess", "bind", "capability_families", "collapse", "evaluate", "formal_proposal", "interval", "paired",
    "paired_sample", "sizes", "stages", "thresholds",
]
