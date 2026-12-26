"""One small calculation whose right answer is known, for rehearsing a rerun.

Runs alone with ``python -I -S reference.py`` and imports the standard library only. It adds the same
synthetic numbers in four number formats and compares each with the exact sum.

Every format uses addition, division by a power of two and rounding, which IEEE 754 fixes to the last
bit. So the output should be the same bytes on every machine, and a difference means something.
"""

import json
import random
import struct
from fractions import Fraction

COUNT, SEED, UNIT = 4096, 31, 1 << 40


def single(value: float) -> float:
    """Round to binary32. Division, addition and this step together equal binary32 arithmetic."""
    return float(struct.unpack("<f", struct.pack("<f", value))[0])


def fixed(value: Fraction, scale: int) -> int:
    return round(value * scale)  # Fraction rounds ties to even.


def calculate(count: int = COUNT, seed: int = SEED) -> dict[str, list[int]]:
    """For each format: the error of the sum, and what changes when the order is reversed.

    Both in units of 2**-40, rounded down.
    """
    source = random.Random(seed)
    # A few large and many small numbers, so that a short format loses the small ones.
    exact = [Fraction(source.getrandbits(20) - (1 << 19), 1 << (4 if i % 64 == 0 else 24)) for i in range(count)]
    total = sum(exact, Fraction(0))

    def add(numbers: list[Fraction], short: bool) -> Fraction:
        result = 0.0
        for number in numbers:
            result += single(float(number)) if short else float(number)
            result = single(result) if short else result
        return Fraction(result)

    def unit(value: Fraction) -> int:
        return value.numerator * UNIT // value.denominator

    found = {}
    for name, short in (("binary32", True), ("binary64", False)):
        forward, back = add(exact, short), add(exact[::-1], short)
        found[name] = [unit(forward - total), unit(back - forward)]
    for scale in (16, 65536):
        whole = Fraction(sum(fixed(number, scale) for number in exact), scale)
        found[f"fixed{scale}"] = [unit(whole - total), 0]
    return found


if __name__ == "__main__":
    print(json.dumps(calculate(), sort_keys=True))
