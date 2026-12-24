"""Boundary to independent acceptance (#24, #27). This module never accepts anything itself."""

from typing import Protocol

from fzkml_common import Record


class Acceptance(Protocol):
    def accepts(self, record: Record) -> bool:
        """True only if someone other than its producer accepted exactly this record."""


class NotPublished:
    """The default until #24 publishes its verdict contract: nothing is accepted."""

    def accepts(self, record: Record) -> bool:
        return False


NOT_PUBLISHED = NotPublished()


def verdict(record: Record, acceptance: Acceptance) -> str:
    return "OBTAINED" if acceptance.accepts(record) else "NOT_OBTAINED"
