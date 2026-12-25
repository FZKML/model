"""Evidence about the operating system (#33, #34, #35, #36).

Issues name this ``src/os/``. That would shadow Python's ``os`` module, so the ownership table
uses ``os_assurance``. Shared by the four parts: the boundary to independent acceptance (#24). Nothing here accepts
anything itself.
"""

from typing import Protocol

from fzkml_common import Record

__all__ = ["NOT_PUBLISHED", "Acceptance", "NotPublished", "verdict"]


class Acceptance(Protocol):
    def accepts(self, record: Record) -> bool:
        """True only if someone other than its producer accepted exactly this record."""


class NotPublished:
    """The default until #24 is integrated: nothing is accepted."""

    def accepts(self, record: Record) -> bool:
        return False


NOT_PUBLISHED = NotPublished()


def verdict(record: Record, acceptance: Acceptance) -> str:
    return "OBTAINED" if acceptance.accepts(record) else "NOT_OBTAINED"
