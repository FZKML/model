"""A paired bootstrap in integers, so that every machine gets the same interval."""

from __future__ import annotations

import random
from collections.abc import Sequence
from fractions import Fraction


def interval(
    differences: Sequence[int], *, resamples: int, seed: int, error: Fraction
) -> tuple[Fraction, Fraction, Fraction]:
    """Mean, lower and upper bound. Resamples whole pairs, percentile method."""
    n = len(differences)
    if n < 2 or not 0 < error < 1:
        raise ValueError("needs two pairs and an error between 0 and 1")
    # getrandbits is specified for the Mersenne Twister and stable between Python versions.
    source = random.Random(seed)
    bits = n.bit_length()

    def draw() -> int:
        while (index := source.getrandbits(bits)) >= n:
            pass
        return differences[index]

    sums = sorted(sum(draw() for _ in range(n)) for _ in range(resamples))
    # Drop at most error / 2 of the resamples on each side.
    skip = int(error / 2 * resamples)
    return Fraction(sum(differences), n), Fraction(sums[skip], n), Fraction(sums[-1 - skip], n)
