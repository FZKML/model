"""Patch proposals from disposable worktrees, with the evidence that they repair something (#23)."""

from .evidence import compare
from .protected import is_protected
from .repairs import Repairs, Worktree
from .worktree import Change, replay

__all__ = ["Change", "Repairs", "Worktree", "compare", "is_protected", "replay"]
