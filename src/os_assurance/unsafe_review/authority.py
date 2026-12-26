"""Reviewer identity and eligibility from the register of #6."""

from collections.abc import Iterable
from typing import Any, Protocol

from fzkml_common import ContractError, Record

DOMAIN = "rust_unsafe"


class Authority(Protocol):
    def verify(self, statement: Any, *, kind: str, role: str, now: str) -> Any: ...


class Register(Protocol):
    """What is used of ``reviewer.Register``."""

    @property
    def authority(self) -> Authority: ...

    def qualified_for(self, reviewer: str, domain: str, authors: Iterable[str], now: str) -> bool: ...


class Appointed:
    """``Reviewers`` for ``assess``: signed statements by people the owner appointed.

    ``statements`` are the reviews with their authenticators. ``authors`` come from the caller, as in
    ``assess``. Everything is asked again each time, because an appointment can end or be revoked.
    """

    def __init__(self, register: Register, statements: Iterable[Any], *, authors: Iterable[str], now: str) -> None:
        self.register, self.authors, self.now = register, list(authors), now
        self.statements = list(statements)

    def identity_verified(self, review: Record) -> bool:
        for statement in self.statements:
            try:
                speaker = self.register.authority.verify(
                    statement, kind="unsafe.review", role="reviewer", now=self.now)
            except ContractError:
                continue
            if statement["record"] == review and speaker.plane == "governance":
                return True
        return False

    def qualified_independent(self, review: Record) -> bool:
        return self.identity_verified(review) and self.register.qualified_for(
            review["payload"]["reviewer"], DOMAIN, self.authors, self.now)
