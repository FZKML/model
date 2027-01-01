"""Find what got worse between two scorecards of the same product and protocol."""

from collections.abc import Sequence
from typing import Any

from fzkml_common import ContractError, Record, verify
from scorecard import bound

from .ledger import CRITICAL, MATRIX, passed

_RANK = {"NOT_MET": 0, "UNASSESSED": 1, "UNDECIDED": 2, "MET": 3}
_CONFIDENCE = 95
_COMPREHENSION = "repository_comprehension"


def _falls(baseline: Record, current: Record) -> dict[str, int]:
    """A code for everything that fell, and the lowest level that depends on it."""
    for card in (baseline, current):
        verify(card)
        if card["envelope"]["kind"] != "scorecard.card":
            raise ContractError("unknown_kind")
    before, after = baseline["payload"], current["payload"]
    if ((before["product"], before["protocol"]) != (after["product"], after["protocol"])
            or baseline["envelope"]["created_at"] > current["envelope"]["created_at"]):
        raise ContractError("cards_not_comparable")
    found: dict[str, int] = {}

    def fell(code: str, level: int) -> None:
        found[code] = min(level, found.get(code, level))

    def supervised(name: str) -> int:
        return 1 if name == _COMPREHENSION else 2

    now = {item["metric"]: item for item in after["metrics"]}
    for old in before["metrics"]:
        name, new = old["metric"], now.get(old["metric"])
        if new is None or _RANK[new["supervised"]] < _RANK[old["supervised"]]:
            fell(f"{name}_regressed", supervised(name))
        elif _RANK[new["independent"]] < _RANK[old["independent"]]:
            fell(f"{name}_regressed", 3)
    kept = {item["category"]: item for item in after["categories"]}
    for old in before["categories"]:
        name, new = old["category"], kept.get(old["category"])
        if (
            new is None or (old["assessed"] and not new["assessed"])
            # Below the whole range that chance explains for the earlier result.
            or new["correct"] * 10_000 < bound(old["correct"], old["tasks"], _CONFIDENCE) * new["tasks"]
        ):
            fell(f"{name}_regressed", supervised(name))
    for level, first in (("supervised", 2), ("independent", 3)):
        if _RANK[after["levels"][level]] < _RANK[before["levels"][level]]:
            fell(f"{level}_level_regressed", first)
    if any(name not in now or now[name]["supervised"] != "MET" for name in CRITICAL):
        # The assistant of level 1 is held to these gates as well.
        fell("critical_regression", 1)
    return found


def regressions(baseline: Record, current: Record) -> tuple[str, ...]:
    """Codes for everything that fell. ``critical_regression`` is among them if a gate fails now.

    Losing the evidence counts as falling: a metric nobody measured again is not still met.
    """
    return tuple(sorted(_falls(baseline, current)))


def alarm(baseline: Record, current: Record, arms: Sequence[str] = ()) -> dict[str, Any] | None:
    """The payload of the event to report for a worse scorecard, or None if nothing fell.

    It names the lowest level that depends on what fell. Reported, it freezes that level and all above it, in
    every domain of this product. ``arms`` are the model arms behind the current result. A monitor must sign
    it: this function reports nothing.
    """
    found = _falls(baseline, current)
    if not found:
        return None
    return {
        "event": "critical_regression", "product": current["payload"]["product"], "domain": None, "level": min(found.values()),
        "withdrawn": None, "arms": sorted(set(arms)), "evidence": current["envelope"]["digest"],
    }


def control_alarm(matrix: Record, arms: Sequence[str] = ()) -> dict[str, Any] | None:
    """The event to report if any CI control did not pass, or None if all twelve did.

    A control nobody assessed counts like a failed one. The controls guard this repository, which both products
    use, so the event covers both, from the first level that needs the controls. Like ``alarm``, it reports nothing.
    """
    verify(matrix)
    if matrix["envelope"]["kind"] != MATRIX:
        raise ContractError("unknown_kind")
    if passed(matrix["payload"]):
        return None
    return {
        "event": "critical_regression", "product": None, "domain": None, "level": 2, "withdrawn": None,
        "arms": sorted(set(arms)), "evidence": matrix["envelope"]["digest"],
    }
