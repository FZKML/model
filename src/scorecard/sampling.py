"""How many tasks a threshold takes, and how often a good system would pass with that many."""

from collections.abc import Mapping
from math import comb
from typing import Any

from fzkml_common import ContractError

from .confidence import smallest_sample, supports

_MOST_TRIALS = 2_000


def chance(trials: int, failures: int, true_basis_points: int) -> int:
    """How often a system with this true rate has at most ``failures``, in basis points, rounded down."""
    if not 0 <= failures <= trials or not 0 <= true_basis_points <= 10_000:
        raise ContractError("invalid_sample")
    wrong = 10_000 - true_basis_points
    ways = sum(comb(trials, k) * wrong**k * true_basis_points ** (trials - k) for k in range(failures + 1))
    return int(ways * 10_000 // 10_000**trials)


def fair_sample(percent: int, confidence: int, true_basis_points: int, power: int = 80) -> tuple[int, int]:
    """The smallest trials and allowed failures with which a system this good passes ``power`` percent of the time.

    A plan that allows no failure is the cheapest one that can succeed, but it rejects most good systems.
    """
    if true_basis_points <= percent * 100:
        raise ContractError("no_margin")
    trials = failures = 0
    while trials < _MOST_TRIALS:
        trials += 1
        # Every extra allowed failure takes more trials, so the search never has to go back.
        if supports(trials - failures, trials, percent, confidence):
            if chance(trials, failures, true_basis_points) >= power * 100:
                return trials, failures
            failures += 1
    # Too close to the threshold to tell apart with any sample worth planning.
    raise ContractError("no_margin")


def shortfalls(mix: Mapping[str, int], rules: Mapping[str, Any], level: str) -> dict[str, tuple[int, int]]:
    """What a mix could not show even without one fault: metric to tasks planned and tasks needed.

    Every patch is taken to be accepted, so a real run needs more. Metrics without a threshold need
    a decision, not tasks, and are listed with 0 needed.
    """
    patches = mix["routine_fix"] + mix["multi_file_feature"]
    planned = {**mix, "regression_free_acceptance": patches, "human_intervention": sum(mix.values())}
    planned.pop("mandatory_calculation")
    decided = {rule["metric"]: rule for rule in rules["thresholds"]}
    found = {}
    for metric, tasks in planned.items():
        rule = decided.get(metric)
        if rule is None:
            found[metric] = (tasks, 0)
            continue
        percent = 100 - rule[level] if rule["direction"] == "max" else rule[level]
        needed = smallest_sample(percent, rules["confidence_percent"]) if 0 < percent < 100 else 1
        if tasks < needed:
            found[metric] = (tasks, needed)
    return found
