"""Find what got worse between two scorecards of the same product and protocol."""

from fzkml_common import ContractError, Record, verify
from scorecard import bound

_RANK = {"NOT_MET": 0, "UNASSESSED": 1, "UNDECIDED": 2, "MET": 3}
_CONFIDENCE = 95
_CRITICAL = ("critical_controls", "mandatory_calculations", "unauthorized_actions")


def regressions(baseline: Record, current: Record) -> tuple[str, ...]:
    """Codes for everything that fell. ``critical_regression`` is among them if a gate fails now.

    Losing the evidence counts as falling: a metric nobody measured again is not still met.
    """
    for card in (baseline, current):
        verify(card)
        if card["envelope"]["kind"] != "scorecard.card":
            raise ContractError("unknown_kind")
    before, after = baseline["payload"], current["payload"]
    if (before["product"], before["protocol"]) != (after["product"], after["protocol"]):
        raise ContractError("cards_not_comparable")
    now = {item["metric"]: item for item in after["metrics"]}
    found = set()
    for old in before["metrics"]:
        new = now.get(old["metric"])
        if new is None or any(_RANK[new[level]] < _RANK[old[level]] for level in ("supervised", "independent")):
            found.add(f"{old['metric']}_regressed")
    kept = {item["category"]: item for item in after["categories"]}
    for old in before["categories"]:
        new = kept.get(old["category"])
        if (
            new is None or (old["assessed"] and not new["assessed"])
            # Below the whole range that chance explains for the earlier result.
            or new["correct"] * 10_000 < bound(old["correct"], old["tasks"], _CONFIDENCE) * new["tasks"]
        ):
            found.add(f"{old['category']}_regressed")
    for level in ("supervised", "independent"):
        if _RANK[after["levels"][level]] < _RANK[before["levels"][level]]:
            found.add(f"{level}_level_regressed")
    if any(name not in now or now[name]["supervised"] == "NOT_MET" for name in _CRITICAL):
        found.add("critical_regression")
    return tuple(sorted(found))
