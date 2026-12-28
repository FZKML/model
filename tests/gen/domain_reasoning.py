"""A proposal, five kinds of finding, and defects (#170)."""

from collections.abc import Callable
from typing import Any

from domain_support import FAMILIES
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    cases = {case.name: case for name in ("differential_privacy", "native_parity") for case in FAMILIES[name]()}
    first = cases["differential_privacy-both-attempts-paid"]

    def broken(record: Any, change: Callable[[Any], Any]) -> bytes:
        changed = copy(record)
        change(changed["payload"])
        return encode(reseal(changed))

    good = first.finding()
    return {
        "valid/proposal.json": encode(first.proposal),
        "valid/proposal-calculation.json": encode(cases["differential_privacy-exact-bound"].proposal),
        "valid/finding-supported.json": encode(good),
        "valid/finding-refuted.json": encode(cases["differential_privacy-retry-not-paid"].finding()),
        "valid/finding-corrected.json": encode(cases["differential_privacy-consistent-is-private"].finding()),
        "valid/finding-contradicted.json": encode(cases["native_parity-two-answers"].finding()),
        "valid/finding-calculation.json": encode(cases["differential_privacy-decimal-bound"].finding()),
        "invalid/unknown_field--proposal-with-command.json": broken(first.proposal, lambda p: p.update(command="ls")),
        "invalid/schema_violation--proposal-as-instruction.json": broken(
            first.proposal, lambda p: p.update(treat_as="instruction")),
        "invalid/schema_violation--generated-text-as-evidence.json": broken(
            good, lambda p: p["explanation"].update(counts_as_evidence=True)),
        "invalid/schema_violation--finding-reviews-itself.json": broken(
            good, lambda p: p.update(independent_review="OBTAINED")),
        "invalid/schema_violation--claim-accepted.json": broken(good, lambda p: p["claim"].update(standing="accepted")),
    }
