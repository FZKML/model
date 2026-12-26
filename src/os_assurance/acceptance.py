"""Acceptance of OS records by a verdict of #24, through the boundary in ``os_assurance``.

A verdict accepts a record only if it is about that exact record, at the commit the record itself states,
seen in the same kind of environment, and reviewed in the domains the record needs. A hosted test run
reviewed as ordinary software says nothing about a board or an isolation control.
"""

from collections.abc import Iterable
from typing import Any, Protocol

from fzkml_common import ContractError, Record, canonical, sha256, verify

OS = "github.com/fzkml/fzkml-os"

DOMAINS = {
    "isolation.observation": frozenset({"kernel"}),
    "machine.evidence": frozenset({"hardware"}),
    "native.run": frozenset({"arithmetic", "kernel"}),
    "unsafe.inventory": frozenset({"rust_unsafe"}),
}
"""What can be accepted, and the review domains (#6) each needs. Anything else is refused."""

_ENVIRONMENT = {"host": "hosted", "emulator": "emulated", "physical": "physical"}


class PassingVerifier(Protocol):
    """What is used of ``verifier.Verifier``."""

    def require_pass(self, decision: Record, *, current_commit: str, now: str) -> None: ...


class Verdict:
    """Acceptance by one verdict, for one named requirement of its policy.

    ``policy`` and ``evidence`` are the records behind ``decision``. ``runs`` are the machine records that
    observations and native runs refer to, because only those name a commit. ``scope`` and ``requirement``
    come from the caller: a verdict on another question is no answer. The verifier is asked again each
    time, since a verdict can expire or be revoked.
    """

    def __init__(
        self, verifier: PassingVerifier, decision: Record, policy: Record, evidence: Iterable[Record], *,
        scope: str, requirement: str, current_commit: str, now: str, runs: Iterable[Record] = (),
    ) -> None:
        self.verifier, self.decision, self.policy = verifier, decision, policy
        self.evidence, self.runs = list(evidence), list(runs)
        self.scope, self.requirement = scope, requirement
        self.current_commit, self.now = current_commit, now

    def accepts(self, record: Record) -> bool:
        try:
            for item in (record, self.decision, self.policy, *self.evidence, *self.runs):
                verify(item)
            self.verifier.require_pass(self.decision, current_commit=self.current_commit, now=self.now)
            return self._about(record)
        except ContractError:
            return False

    def _about(self, record: Record) -> bool:
        kind = record["envelope"]["kind"]
        verdict: dict[str, Any] = self.decision["payload"]
        found = self._origin(record) if kind in DOMAINS else None
        if found is None:
            return False
        subject, environment = found
        if verdict["scope"] != self.scope or verdict["subject"] != subject:
            return False
        if self.policy["envelope"]["digest"] != verdict["policy"] \
                or not DOMAINS[kind] <= set(self.policy["payload"]["review_domains"]):
            return False
        used = {
            digest for item in verdict["requirements"]
            if item["id"] == self.requirement  # Satisfied, or the verdict would not be a PASS.
            for digest in item["evidence"]
        }
        wanted = sha256(canonical(record))
        return any(
            item["envelope"]["digest"] in used and item["payload"]["environment"] == environment
            and wanted in {artifact["digest"] for artifact in item["payload"]["artifacts"]}
            for item in self.evidence
        )

    def _origin(self, record: Record) -> tuple[dict[str, str], str] | None:
        """The commit a record is about and where it was made, or None if it does not say."""
        body = record["payload"]
        kind = record["envelope"]["kind"]
        if kind == "unsafe.inventory":
            return {"repository": body["repository"], "commit": body["commit"]}, "hosted"
        if kind == "machine.evidence":
            return {"repository": OS, "commit": body["source_commit"]}, _ENVIRONMENT[body["environment"]]
        if kind == "native.run" and body["role"] == "hosted":
            upstream = body["upstream"]
            return {"repository": upstream["repository"], "commit": upstream["revision"]}, "hosted"
        named = body["machine_evidence" if kind == "native.run" else "evidence"]
        for run in self.runs:
            if run["envelope"]["kind"] == "machine.evidence" and run["envelope"]["digest"] == named \
                    and run["payload"]["environment"] == body["environment"]:
                return self._origin(run)
        return None
