"""Exact one-sided binomial bounds, in whole numbers. No floats, so every machine agrees."""

from functools import cache
from math import comb


def _tail(successes: int, trials: int, share: int, whole: int) -> int:
    """P(at least ``successes``) times ``whole ** trials``, if each succeeds with share/whole."""
    return sum(
        comb(trials, k) * share**k * (whole - share) ** (trials - k) for k in range(successes, trials + 1)
    )


@cache
def supports(successes: int, trials: int, percent: int, confidence: int) -> bool:
    """Whether the lower confidence bound of successes/trials reaches ``percent``."""
    if trials == 0:
        return False
    return _tail(successes, trials, percent, 100) * 100 <= (100 - confidence) * 100**trials


@cache
def bound(successes: int, trials: int, confidence: int) -> int:
    """The lower bound in basis points, rounded down."""
    low, high = 0, 10_000
    while low < high:
        middle = (low + high + 1) // 2
        if _tail(successes, trials, middle, 10_000) * 100 <= (100 - confidence) * 10_000**trials:
            low = middle
        else:
            high = middle - 1
    return low


def smallest_sample(percent: int, confidence: int, failures: int = 0) -> int:
    """How many trials it takes to support ``percent`` with this many failures."""
    trials = failures + 1
    while not supports(trials - failures, trials, percent, confidence):
        trials += 1
    return trials
