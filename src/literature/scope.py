"""Conditions that can be compared without judgement: named values and exact numbers."""

from fractions import Fraction
from typing import Any

from fzkml_common import ContractError

Condition = dict[str, Any]


def number(text: str) -> Fraction | None:
    """An exact value. Floating point never takes part, so 0.1 is one tenth."""
    try:
        # Only plain digits. An exponent could name a number too large to hold.
        return Fraction(text) if set(text) <= set("0123456789+-./") else None
    except (ValueError, ZeroDivisionError):
        return None


def check(condition: Condition) -> None:
    if condition["relation"] != "one_of" and (
        len(condition["values"]) != 1 or number(condition["values"][0]) is None
    ):
        raise ContractError("invalid_condition", "a bound is one exact number")


def _same(a: str, b: str) -> bool:
    x, y = number(a), number(b)
    return a == b or (x is not None and x == y)


def holds(condition: Condition, observed: str) -> bool:
    if condition["relation"] == "one_of":
        return any(_same(value, observed) for value in condition["values"])
    seen, bound = number(observed), number(condition["values"][0])
    if seen is None or bound is None:
        return False
    return seen >= bound if condition["relation"] == "at_least" else seen <= bound


def _apart(a: Condition, b: Condition) -> bool:
    """No value satisfies both."""
    if a["relation"] == "one_of":
        return not any(holds(b, value) for value in a["values"])
    if b["relation"] == "one_of":
        return _apart(b, a)
    if a["relation"] == b["relation"]:
        return False
    low, high = (a, b) if a["relation"] == "at_least" else (b, a)
    return not holds(high, low["values"][0])


def overlap(ours: list[Condition], theirs: list[Condition]) -> str:
    """``separate``, ``shared`` or ``unknown``. Silence about a quantity is not agreement."""
    pairs = [(a, b) for a in ours for b in theirs if a["quantity"] == b["quantity"]]
    if any(_apart(a, b) for a, b in pairs):
        return "separate"
    named = {a["quantity"] for a, _ in pairs}
    every = {item["quantity"] for item in (*ours, *theirs)}
    return "shared" if every and named == every else "unknown"
