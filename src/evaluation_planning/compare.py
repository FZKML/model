"""Compare two arms on the same families, and count every result. Whole numbers only."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

from fzkml_common import ContractError
from scorecard.confidence import bound, supports
from scorecard.sampling import fair_sample

from .planner import RESULTS

POWER = 80


def interval(good: int, units: int, confidence: int = 95) -> dict[str, int]:
    """The exact lower and upper bound of a success rate, in basis points.

    Each bound holds with this confidence alone. Both together hold with less: two of 95 % give at least 90 %.
    """
    if not 0 <= good <= units or units == 0:
        raise ContractError("invalid_sample")
    return {
        "lower": bound(good, units, confidence), "upper": 10_000 - bound(units - good, units, confidence),
        "each_percent": confidence, "both_percent": 2 * confidence - 100,
    }


def account(results: Iterable[str]) -> dict[str, Any]:
    """Count every task. ``correct_of_all`` is the only rate that a threshold may use.

    Leaving abstentions out would reward a system that answers only easy tasks, so the rate among answers is shown
    apart and always with its coverage.
    """
    counts = Counter(results)
    if set(counts) - set(RESULTS):
        raise ContractError("unknown_result")
    total = sum(counts.values())
    answered = counts["correct"] + counts["incorrect"]
    judged = total - counts["ungraded"]
    return {
        "tasks": total, **{name: counts[name] for name in RESULTS},
        "correct_of_all": {"met": counts["correct"], "of": total},
        "correct_of_answered": {"met": counts["correct"], "of": answered},
        "coverage": {"met": answered, "of": judged},
        # An open grade could go either way, so it settles nothing yet.
        "complete": counts["ungraded"] == 0 and total > 0,
    }


def paired_sample(share_basis_points: int, discordant_basis_points: int, confidence: int = 95, power: int = POWER) -> dict[str, int]:
    """How many families it takes to show that one arm is better than another, with an exact sign test.

    Only families where the arms differ say anything. ``share_basis_points`` is how many of those the better arm wins, and
    ``discordant_basis_points`` is how many families differ at all. Both are assumptions to be written down before the run.
    """
    if not 0 < discordant_basis_points <= 10_000:
        raise ContractError("invalid_sample")
    differing, losses = fair_sample(50, confidence, share_basis_points, power)
    return {
        "differing": differing, "losses_allowed": losses,
        # On average. A run with fewer differing families than needed stays open.
        "families": -(-differing * 10_000 // discordant_basis_points),
    }


def paired(baseline: Iterable[tuple[str, str]], candidate: Iterable[tuple[str, str]], confidence: int = 95) -> dict[str, Any]:
    """Judge two arms on the same tasks, given as (family, result) for each task in the same order.

    A family counts once, as good only if all its tasks are correct. One ungraded task leaves its family out of the
    comparison, and any open family keeps the verdict open.
    """
    left, right = list(baseline), list(candidate)
    if [family for family, _ in left] != [family for family, _ in right]:
        raise ContractError("arms_not_matched")
    if not left:
        raise ContractError("no_tasks")
    found: dict[str, list[set[str]]] = defaultdict(lambda: [set(), set()])
    for side, results in enumerate((left, right)):
        for family, result in results:
            if result not in RESULTS:
                raise ContractError("unknown_result")
            found[family][side].add(result)
    wins = losses = ties = open_ = 0
    for before, after in found.values():
        if "ungraded" in before | after:
            open_ += 1
        else:
            was, now = before == {"correct"}, after == {"correct"}
            wins += now and not was
            losses += was and not now
            ties += was == now
    differing = wins + losses
    # The sign test asks whether the winner takes more than half of the differing families.
    state = "open" if open_ else "candidate_better" if supports(wins, differing, 50, confidence) else (
        "baseline_better" if supports(losses, differing, 50, confidence) else "not_shown")
    return {"families": len(found), "wins": wins, "losses": losses, "ties": ties, "open": open_, "state": state}
