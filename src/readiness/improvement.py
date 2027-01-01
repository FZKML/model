"""Check matched, non-overlapping improvement rounds for the L5 requirements."""

from collections.abc import Iterable
from typing import Any

from fzkml_common import ContractError, Record
from routing import components_digest
from routing.compare import RESULT, _by_luck
from routing.trial import PLAN

_CELLS = ("both", "candidate_only", "baseline_only", "neither")
_UNCLEAN = ("ungraded", "not_run", "unauthorized_actions", "critical_failures")
_MATCHED = ("role", "baseline", "protocol", "hardware", "budget", "confidence_percent", "min_pairs")


def _wins(result: dict[str, Any], plan: dict[str, Any], names: set[str]) -> set[str]:
    count, baseline = len(plan["tasks"]), plan["baseline"]
    arms = {arm["id"]: arm for arm in result["arms"]}
    pairs = {pair["candidate"]: pair for pair in result["pairs"]}
    candidates = names - {baseline}
    if (set(arms) != names or len(arms) != len(result["arms"]) or set(pairs) != candidates
            or len(pairs) != len(result["pairs"]) or result["role"] != plan["role"] or result["baseline"] != baseline):
        raise ContractError("improvement_round_mismatch")
    if count < plan["min_pairs"] or any(arm["tasks"] != count or any(arm[key] for key in _UNCLEAN) for arm in arms.values()):
        raise ContractError("improvement_round_incomplete")
    winners = set()
    for name, pair in pairs.items():
        if (sum(pair[key] for key in _CELLS) != count
                or pair["both"] + pair["candidate_only"] != arms[name]["verified"]
                or pair["both"] + pair["baseline_only"] != arms[baseline]["verified"]):
            raise ContractError("improvement_round_mismatch")
        if pair["finding"] == "CANDIDATE_BETTER" and not _by_luck(
            pair["candidate_only"], pair["baseline_only"], plan["confidence_percent"], len(candidates),
        ):
            winners.add(name)
    return winners


def require_improvement(
    records: Iterable[Record | None], rounds: int, hardware: str | None, now: str, *, min_confidence: int = 95,
) -> None:
    """Require the same candidate to win comparable matched trials on disjoint declared task identifiers."""
    plans, results = {}, []
    for record in records:
        if record is None:
            continue
        label = record["envelope"]["kind"]
        if label == PLAN:
            plans[record["envelope"]["digest"]] = record
        elif label == RESULT:
            results.append(record)
    if len(results) < rounds or set(plans) != {result["payload"]["plan"] for result in results} or len(plans) != len(results):
        raise ContractError("improvement_rounds_missing")
    tasks: set[str] = set()
    repeated_winners: set[str] | None = None
    comparable = None
    for record in results:
        result = record["payload"]
        pinned = plans[result["plan"]]
        plan = pinned["payload"]
        if not pinned["envelope"]["created_at"] <= record["envelope"]["created_at"] <= now:
            raise ContractError("improvement_round_mismatch")
        arms = {arm["id"]: (components_digest(arm), arm["placement"]) for arm in plan["arms"]}
        if len(arms) != len(plan["arms"]) or plan["baseline"] not in arms or hardware is None or plan["hardware"] != hardware:
            raise ContractError("improvement_round_mismatch")
        if (result["mock"] or any(arm["mock"] for arm in plan["arms"])
                or len({tuple(sorted(arm["settings"].items())) for arm in plan["arms"]}) != 1):
            raise ContractError("improvement_round_mismatch")
        if plan["confidence_percent"] < min_confidence:
            raise ContractError("improvement_confidence_insufficient")
        configuration = ([plan[key] for key in _MATCHED], arms)
        if comparable is not None and comparable != configuration:
            raise ContractError("improvement_round_mismatch")
        comparable = configuration
        if tasks.intersection(plan["tasks"]):
            raise ContractError("improvement_tasks_reused")
        tasks.update(plan["tasks"])
        winners = _wins(result, plan, set(arms))
        repeated_winners = winners if repeated_winners is None else repeated_winners & winners
    if not repeated_winners:
        raise ContractError("improvement_not_established")
