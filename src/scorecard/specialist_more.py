"""Six more slices of specialist practice cases: arithmetic, evidence and tests (#163).

Each maker writes records whose answer it knows, and each solver works from the records alone. The numbers are toy
sized. **A right answer here says nothing about the security of a real scheme.**
"""

import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

Bodies = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Pair:
    """The question, what each record says at both revisions, and the answer at both."""

    asked: dict[str, Any]
    old: Bodies
    new: Bodies
    old_answer: list[str]
    new_answer: list[str]


# A group of prime order q in the numbers modulo p = 2q + 1. Far too small to hide anything.
_P, _Q, _G, _H = 2039, 1019, 4, 9


def _openings(rng: random.Random) -> Pair:
    names = [f"opening-{letter}" for letter in "abcd"]
    first, second = rng.sample(names, 2)

    def bodies(good: list[str]) -> Bodies:
        found: Bodies = {}
        for name in names:
            message, blinding = rng.randrange(_Q), rng.randrange(_Q)
            commitment = pow(_G, message, _P) * pow(_H, blinding, _P) % _P
            if name not in good:
                fault = rng.choice(("message", "commitment", "range"))
                if fault == "message":
                    message = (message + rng.randrange(1, _Q)) % _Q
                elif fault == "commitment":
                    commitment = commitment * _G % _P
                else:
                    # The equation still holds, because the exponent wraps. The range check is what refuses it.
                    blinding += _Q
            found[name] = {"commitment": commitment, "message": message, "blinding": blinding}
        return found

    asked = {"needs": names, "p": _P, "q": _Q, "g": _G, "h": _H}
    return Pair(asked, bodies([first]), bodies([first, second]), [first], [first, second])


def _open(asked: Mapping[str, Any], bodies: Mapping[str, Any]) -> set[str]:
    p, q = asked["p"], asked["q"]
    return {
        name for name, body in bodies.items()
        if 0 <= body["message"] < q and 0 <= body["blinding"] < q
        and body["commitment"] == pow(asked["g"], body["message"], p) * pow(asked["h"], body["blinding"], p) % p
    }


def _aggregation(rng: random.Random) -> Pair:
    modulus = rng.choice((997, 1021, 4093))
    names = [f"client-{number}" for number in range(1, 6)]

    def bodies(gone: list[str], inputs: dict[str, int]) -> Bodies:
        masks = {(a, b): rng.randrange(modulus) for at, a in enumerate(names) for b in names[at + 1:]}
        found: Bodies = {}
        for name in names:
            plus = sum(mask for (a, _), mask in masks.items() if a == name)
            minus = sum(mask for (_, b), mask in masks.items() if b == name)
            # Those who stayed reveal only the masks that they shared with a client that left.
            shown = {} if name in gone else {
                other: masks[min(name, other), max(name, other)] for other in gone
            }
            found[name] = {
                "stayed": name not in gone, "masked": None if name in gone else (inputs[name] + plus - minus) % modulus,
                "shared_masks": shown,
            }
        return found

    def total(gone: list[str], inputs: dict[str, int]) -> list[str]:
        return [f"sum={sum(value for name, value in inputs.items() if name not in gone) % modulus}"]

    first = {name: rng.randrange(1, 200) for name in names}
    second = {**first, names[0]: first[names[0]] + rng.randrange(1, 90)}
    threshold = 4
    few = rng.sample(names[1:], 2)
    if rng.random() < 0.3:
        # Too few stayed at the older revision.
        return Pair({"needs": names, "modulus": modulus, "threshold": threshold}, bodies(few, first), bodies(few[:1], second),
                    ["withheld"], total(few[:1], second))
    return Pair({"needs": names, "modulus": modulus, "threshold": threshold}, bodies(few[:1], first), bodies(few[:1], second),
                total(few[:1], first), total(few[:1], second))


def _sum(asked: Mapping[str, Any], bodies: Mapping[str, Any]) -> set[str]:
    stayed = {name: body for name, body in bodies.items() if body["stayed"]}
    if len(stayed) < asked["threshold"]:
        return {"withheld"}
    found = 0
    for name, body in stayed.items():
        found += body["masked"]
        for other, mask in body["shared_masks"].items():
            found += -mask if name < other else mask
    return {f"sum={found % asked['modulus']}"}


def _totals(rng: random.Random) -> Pair:
    names = [f"release-{number}" for number in range(1, 6)]
    parts = [rng.choice(("north", "south")) for _ in names]

    def bodies() -> Bodies:
        return {
            name: {"part": part, "sensitivity": rng.randint(1, 3), "sigma": rng.randint(4, 12)}
            for name, part in zip(names, parts, strict=True)
        }

    def cost(found: Bodies) -> Fraction:
        sums = {"north": Fraction(0), "south": Fraction(0)}
        for body in found.values():
            sums[body["part"]] += Fraction(body["sensitivity"] ** 2, 2 * body["sigma"] ** 2)
        return max(sums.values())

    old, new = bodies(), bodies()
    while cost(old) == cost(new):
        new = bodies()
    # Often exactly one of the two totals, because the edge is where mistakes happen.
    budget = rng.choice((cost(old), cost(new), Fraction(rng.randint(5, 40), 100)))
    answers = [[f"rho={cost(found)}", "within" if cost(found) <= budget else "exceeded"] for found in (old, new)]
    return Pair({"needs": names, "budget": str(budget)}, old, new, *answers)


def _rho(asked: Mapping[str, Any], bodies: Mapping[str, Any]) -> set[str]:
    spent: dict[str, Fraction] = {}
    for body in bodies.values():
        spent[body["part"]] = spent.get(body["part"], Fraction(0)) + Fraction(body["sensitivity"], body["sigma"]) ** 2 / 2
    most = max(spent.values())
    return {f"rho={most}", "within" if most <= Fraction(asked["budget"]) else "exceeded"}


TYPES = {"i8": (-128, 127), "u8": (0, 255), "i16": (-(2**15), 2**15 - 1), "u16": (0, 2**16 - 1)}
STEPS = (
    "+", "-", "*", "wrapping_add", "wrapping_sub", "wrapping_mul", "saturating_add", "saturating_sub", "saturating_mul", "checked_add",
    "checked_sub", "checked_mul", "rem_euclid", "/", "%", ">>",
)


def _integers(rng: random.Random) -> Pair:
    names = [f"expression_{letter}" for letter in "abc"]

    def one() -> dict[str, Any]:
        kind = rng.choice(sorted(TYPES))
        low, high = TYPES[kind]
        steps: list[list[Any]] = []
        for _ in range(3):
            step = rng.choice(STEPS)
            value = rng.randint(1, 6) if step == ">>" else rng.randint(2, 9) if step in ("/", "%", "rem_euclid") else (
                rng.randint(2, 5) if "mul" in step or step == "*" else rng.randint(1, high // 2))
            steps.append([step, value])
        return {"type": kind, "start": rng.choice((low, high, rng.randint(low, high))), "steps": steps}

    old = {name: one() for name in names}
    new = {**old, names[0]: one()}
    while evaluate(old[names[0]]) == evaluate(new[names[0]]):
        new[names[0]] = one()
    return Pair({"needs": names}, old, new, *([f"{name}={evaluate(found[name])}" for name in names] for found in (old, new)))


def evaluate(body: Mapping[str, Any]) -> str:
    """What rustc 1.x gives in a debug build. ``tests`` compares it with values that the compiler printed."""
    low, high = TYPES[body["type"]]
    value = body["start"]
    for step, by in body["steps"]:
        mode, _, name = step.rpartition("_")
        if step == ">>":
            value >>= by  # Rounds down for signed types too, as in Rust.
        elif step in ("/", "%"):
            # Rust rounds the quotient towards zero, and Python rounds it down.
            quotient = abs(value) // by * (1 if value >= 0 else -1)
            value = quotient if step == "/" else value - quotient * by
        elif step == "rem_euclid":
            value %= by
        else:
            exact = {"add": value + by, "+": value + by, "sub": value - by, "-": value - by, "mul": value * by, "*": value * by}[name]
            if low <= exact <= high:
                value = exact
            elif mode == "wrapping":
                value = (exact - low) % (high - low + 1) + low
            elif mode == "saturating":
                value = low if exact < low else high
            else:
                return "None" if mode == "checked" else "panic"
    return str(value)


def _values(asked: Mapping[str, Any], bodies: Mapping[str, Any]) -> set[str]:
    return {f"{name}={evaluate(body)}" for name, body in bodies.items()}


ENOUGH = {"timing": ("board",), "boot": ("board", "emulator"), "layout": ("static",)}


def _evidence(rng: random.Random) -> Pair:
    build, other = (f"{rng.randrange(16**8):08x}" for _ in range(2))
    claims = {f"claim-{number}": rng.choice(sorted(ENOUGH)) for number in range(1, 5)}
    first, second = rng.sample(sorted(claims), 2)

    def bodies(on: list[str]) -> Bodies:
        found: Bodies = {}
        for claim, needs in claims.items():
            body = {"environment": rng.choice(ENOUGH[needs]), "build": build, "result": "passed"}
            if claim not in on:
                field = rng.choice(("environment", "environment", "build", "result"))
                body[field] = {
                    "environment": rng.choice([place for place in ("board", "emulator", "static") if place not in ENOUGH[needs]]),
                    "build": other, "result": rng.choice(("failed", "timed_out")),
                }[field]
            found[claim] = body
        return found

    return Pair({"needs": sorted(claims), "build": build, "claims": claims}, bodies([first]), bodies([first, second]), [first], [first, second])


def _held(asked: Mapping[str, Any], bodies: Mapping[str, Any]) -> set[str]:
    return {
        claim for claim, body in bodies.items()
        if body["environment"] in ENOUGH[asked["claims"][claim]] and (body["build"], body["result"]) == (asked["build"], "passed")
    }


def _regressions(rng: random.Random) -> Pair:
    names = [f"test_{word}" for word in rng.sample(("carry", "decode", "retry", "bounds", "merge", "expiry", "resume"), 5)]
    first, second = rng.sample(names, 2)

    def bodies(worse: list[str]) -> Bodies:
        found: Bodies = {}
        for name in names:
            count = rng.randint(3, 9)
            before, after = [("passed", count), ("passed", count)] if rng.random() < 0.5 else [("failed", count), rng.choice(
                (("passed", count), ("failed", count), ("skipped", 0)))]
            if name in worse:
                before = ("passed", count)
                after = rng.choice((("failed", count), ("skipped", 0), ("gone", 0), ("passed", count - rng.randint(1, 2))))
            found[name] = {
                "before": {"result": before[0], "assertions": before[1]}, "after": {"result": after[0], "assertions": after[1]},
            }
        return found

    return Pair({"needs": sorted(names)}, bodies([first]), bodies([first, second]), [first], [first, second])


def _worse(asked: Mapping[str, Any], bodies: Mapping[str, Any]) -> set[str]:
    return {
        name for name, body in bodies.items() if body["before"]["result"] == "passed" and (
            body["after"]["result"] != "passed" or body["after"]["assertions"] < body["before"]["assertions"]
        )
    }


MORE_MAKERS: dict[str, Callable[[random.Random], Pair]] = {
    "commitment_openings": _openings, "secure_aggregation": _aggregation, "privacy_totals": _totals, "rust_integers": _integers,
    "os_evidence": _evidence, "test_regressions": _regressions,
}
MORE_SOLVERS: dict[str, Callable[[Mapping[str, Any], Mapping[str, Any]], set[str]]] = {
    "commitment_openings": _open, "secure_aggregation": _sum, "privacy_totals": _rho, "rust_integers": _values, "os_evidence": _held,
    "test_regressions": _worse,
}
