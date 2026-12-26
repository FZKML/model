"""Boundary to independent acceptance (#24). This module never accepts anything itself."""

from collections.abc import Iterable
from typing import Any, Protocol

from fzkml_common import ContractError, Record, canonical, reference, sha256, verify


class Acceptance(Protocol):
    def accepts(self, record: Record) -> bool:
        """True only if someone other than its producer accepted exactly this record."""


class NotPublished:
    """The default when the caller holds no verdict: nothing is accepted."""

    def accepts(self, record: Record) -> bool:
        return False


NOT_PUBLISHED = NotPublished()


class PassingVerifier(Protocol):
    """What is used of ``verifier.Verifier``."""

    def require_pass(self, decision: Record, *, current_commit: str, now: str) -> None: ...


class Verdict:
    """Acceptance by one verdict of #24, for one named requirement.

    ``evidence`` are the evidence records behind the decision. A receipt is accepted
    only if its exact canonical bytes are an artifact of evidence that satisfied
    ``requirement``. ``scope`` and ``requirement`` come from the caller, because a
    verdict on something else says nothing about this receipt. The verifier is asked
    again each time, since a verdict can expire or be revoked.
    """

    def __init__(
        self, verifier: PassingVerifier, decision: Record, evidence: Iterable[Record], *,
        scope: str, requirement: str, current_commit: str, now: str,
    ) -> None:
        self.verifier, self.decision, self.evidence = verifier, decision, list(evidence)
        self.scope, self.requirement = scope, requirement
        self.current_commit, self.now = current_commit, now

    def accepts(self, record: Record) -> bool:
        return bool(self.basis(record))

    def basis(self, record: Record) -> list[dict[str, str]]:
        """The verdict and the evidence that names this record, as ``inputs`` entries. Empty: not accepted."""
        try:
            verify(record)
            verify(self.decision)
            if self.decision["envelope"]["created_at"] > self.now:
                return []  # A time before the verdict existed would also be before its expiry.
            self.verifier.require_pass(self.decision, current_commit=self.current_commit, now=self.now)
            evidence = self._names(record)
        except ContractError:
            return []
        return [reference("verdict", self.decision), reference("verdict_evidence", evidence)] if evidence else []

    def _names(self, record: Record) -> Record | None:
        body: dict[str, Any] = self.decision["payload"]
        about = record["payload"]
        if record["envelope"]["kind"] != "ci_receipt.receipt":
            return None
        # A receipt uses GitHub's name. The review and verdict contracts use this form of it.
        subject = {"repository": f"github.com/{about['repository']['name'].lower()}",
                   "commit": about["commit"]}
        if body["scope"] != self.scope or body["subject"] != subject:
            return None
        used = {
            digest for item in body["requirements"]
            if item["id"] == self.requirement  # Satisfied, or the verdict would not be a PASS.
            for digest in item["evidence"]
        }
        wanted = sha256(canonical(record))
        for item in self.evidence:
            verify(item)
            if item["envelope"]["digest"] in used \
                    and wanted in {artifact["digest"] for artifact in item["payload"]["artifacts"]}:
                return item
        return None


def verdict(record: Record, acceptance: Acceptance) -> str:
    return "OBTAINED" if acceptance.accepts(record) else "NOT_OBTAINED"
