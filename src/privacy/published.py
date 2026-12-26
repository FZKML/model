"""Recalculate what Core publishes about privacy accounting and colluding observers.

Core's records are results of its own code. Here the same results are derived again from the stated
parameters, in exact arithmetic and with none of that code. Agreement shows that the arithmetic is
right. It does not show that the theorem applies, that noise is added, or that a view is complete.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from fractions import Fraction
from itertools import combinations
from typing import Any

from fzkml_common import ContractError

from .accounting import log_ratio_upper

MECHANISM = "specs/privacy/mechanism-pilot-a1-v1.json"
RUNTIME = "specs/privacy/observer-runtime-pilot-a1-v2.json"
_EXACT = re.compile(r"(0|[1-9][0-9]*)(?:/([1-9][0-9]*))?")
_STEP = re.compile(r"r[0-9]+ (.+)")
_FREE = ("reservation metadata", "identical redelivery", "no-release successor")
Check = dict[str, Any]


def exact(value: object) -> Fraction:
    """A nonnegative whole number or reduced fraction, written as text.

    A decimal is refused: a rounded epsilon can lie below the true one.
    """
    found = _EXACT.fullmatch(value) if isinstance(value, str) else None
    if found is None:
        raise ContractError("number_not_exact")
    result = Fraction(int(found[1]), int(found[2] or 1))
    if str(result) != value:
        raise ContractError("number_not_reduced")
    return result


def _check(name: str, published: object, computed: object) -> Check:
    if isinstance(computed, Fraction):
        computed = str(computed)
    return {"check": name, "published": published, "computed": computed, "agrees": published == computed}


def within(a: int, b: int, bound: int) -> Fraction:
    """P(|L| <= bound) for discrete Laplace noise with p = a/b."""
    p = Fraction(a, b)
    return (1 - p) / (1 + p) * (1 + 2 * sum((p**k for k in range(1, bound + 1)), Fraction(0)))


def mechanism_checks(record: dict[str, Any]) -> Iterator[Check]:
    """Every published profile, from the sensitivity and p = a/b alone."""
    sensitivity = record["results"]["sensitivity_used"]
    for profile in record["results"]["profiles"]:
        a, b, cap = profile["a"], profile["b"], profile["epsilon_cap"]
        if not (type(a) is type(b) is int and 0 < a < b):
            raise ContractError("noise_parameters")
        published = exact(profile["epsilon_upper"])
        yield _check(f"epsilon_upper/{cap}", profile["epsilon_upper"], sensitivity * Fraction(b - a, a))
        yield _check(f"epsilon_covers_theorem/{cap}", True, published >= sensitivity * log_ratio_upper(a, b))
        yield _check(f"epsilon_within_cap/{cap}", True, published <= exact(cap))
        for denominator, chance in sorted(profile["p_abs_noise_at_most_half_denominator"].items()):
            exact(chance)
            yield _check(f"accuracy/{cap}/{denominator}", chance, within(a, b, int(denominator) // 2))


def replay(steps: Iterable[list[str]], charge: Fraction, budget: Fraction) -> tuple[Fraction, list[Check]]:
    """Run the published scenario under its own rules: charge first, never refund, refuse at the cap."""
    spent, open_reservation, checks = Fraction(0), False, []
    for number, (label, published) in enumerate(steps):
        found = _STEP.fullmatch(label)
        what = found[1] if found else ""
        if what in ("reservation charged", "retry reservation"):
            fits = spent + charge <= budget
            spent, open_reservation = (spent + charge, True) if fits else (spent, False)
            due = "recorded" if fits else "refused"
        elif what == "model released":
            due, open_reservation = "recorded" if open_reservation else "refused", False
        elif what.startswith("aborted"):
            due, open_reservation = "recorded", False
        elif what in _FREE:
            due = "recorded"
        else:
            raise ContractError("unknown_accounting_step")
        checks.append(_check(f"step/{number + 1}", published.split(":")[0], due))
    return spent, checks


def accounting_checks(accounting: dict[str, Any], mechanism: dict[str, Any]) -> Iterator[Check]:
    results, rows = accounting["results"], accounting["classification"]
    scenario = results["scenario"]
    yield _check("mechanism_version", accounting["mechanism_version"], mechanism["version"])
    yield _check("sensitivity", results["sensitivity_used"], mechanism["results"]["sensitivity_used"])
    charges = {p["epsilon_cap"]: p["epsilon_upper"] for p in mechanism["results"]["profiles"]}
    published = scenario["charged_epsilon_per_reservation"]
    yield _check("charge_per_reservation", published, charges.get(scenario["epsilon_cap_per_round"]))
    spent, steps = replay(scenario["steps"], exact(published), exact(scenario["budget"]))
    yield from steps
    yield _check("epsilon_spent", scenario["epsilon_spent"], spent)
    yield _check("classified_views", results["classified_views"], len(rows))
    for design in ("today", "target"):
        counts = Counter(row[design] for row in rows)
        stated = results["counts"][design]
        yield _check(f"counts/{design}", stated, {key: counts[key] for key in sorted({*stated, *counts})})
        bare = {row["observer"] for row in rows if row[design] == "explicitly-unprotected"}
        clear = {row["observer"]: row["observer"] not in bare for row in rows}
        yield _check(f"no_unprotected_view/{design}", results[f"no_unprotected_view_{design}"], clear)


def scope(accounting: dict[str, Any], runtime: dict[str, Any] | None) -> dict[str, Any]:
    """Whom the published epsilon could speak about, and what it leaves unsaid."""
    rows = accounting["classification"]
    result: dict[str, Any] = {}
    for design in ("today", "target"):
        bare = {row["observer"] for row in rows if row[design] == "explicitly-unprotected"}
        paid = {row["observer"] for row in rows if row[design] == "accounted-release"}
        # A charge says nothing for an observer who also sees the value without noise.
        result[design] = {"accounted": sorted(paid - bare), "accounted_but_exposed": sorted(paid & bare)}
    gaps = set()
    if "delta" not in accounting["results"]["scenario"]:
        gaps.add("delta_not_stated")
    known = {(row["observer"], row["item"]) for row in rows}
    for change in (runtime or {}).get("changed_since_v1", []):
        where = change["observer"], change["item"]
        code = "classified_before_the_runtime_changed" if where in known else "changed_view_not_classified"
        gaps.add(f"{code}: {'/'.join(where)}")
    result["gaps"] = sorted(gaps)
    return result


# Colluding observers

Row = list[Fraction]


def _spans(rows: list[Row], target: Row) -> bool:
    """Is ``target`` a rational combination of ``rows``?"""

    def rank(matrix: list[Row]) -> int:
        matrix, done = [list(row) for row in matrix], 0
        for column in range(len(target)):
            pivot = next((i for i in range(done, len(matrix)) if matrix[i][column]), None)
            if pivot is None:
                continue
            matrix[done], matrix[pivot] = matrix[pivot], matrix[done]
            for i in range(done + 1, len(matrix)):
                if matrix[i][column]:
                    factor = matrix[i][column] / matrix[done][column]
                    matrix[i] = [x - factor * y for x, y in zip(matrix[i], matrix[done], strict=True)]
            done += 1
        return done

    return rank(rows) == rank([*rows, target])


def coalitions(weights: list[int], recipients: int, threshold: int) -> dict[str, list[list[str]]]:
    """Smallest groups that can compute the weighted sum or one client's update.

    Each update is shared with a random polynomial of degree ``threshold - 1``. A recipient holds one
    point per client. Coordinator, authority and auditor hold enough points of the weighted sum.
    """
    clients = len(weights)
    if not (1 < threshold <= recipients <= 8 and 0 < clients <= 8 and all(w > 0 for w in weights)):
        raise ContractError("sharing_parameters")

    def form(entries: dict[tuple[int, int], int]) -> Row:
        # Unknowns: coefficient k of client i. Coefficient 0 is the update.
        return [Fraction(entries.get((i, k), 0)) for i in range(clients) for k in range(threshold)]

    pooled = [form({(i, k): w for i, w in enumerate(weights)}) for k in range(threshold)]
    knows = {f"client-{i + 1}": [form({(i, k): 1}) for k in range(threshold)] for i in range(clients)}
    knows |= {
        f"recipient-{j}": [form({(i, k): j**k for k in range(threshold)}) for i in range(clients)]
        for j in range(1, recipients + 1)
    }
    knows |= {role: pooled for role in ("coordinator", "authority", "auditor")}
    targets = {"S": pooled[0]} | {f"u{i + 1}": form({(i, 0): 1}) for i in range(clients)}
    found: dict[str, list[list[str]]] = {}
    for name, target in targets.items():
        smallest: list[set[str]] = []
        for size in range(1, len(knows) + 1):
            for group in combinations(sorted(knows), size):
                if not any(less <= set(group) for less in smallest) and _spans(
                    [row for role in group for row in knows[role]], target
                ):
                    smallest.append(set(group))
        found[name] = sorted(sorted(group) for group in smallest)
    return found


def coalition_checks(
    runtime: dict[str, Any], *, weights: list[int], recipients: int, threshold: int
) -> Iterator[Check]:
    computed = coalitions(weights, recipients, threshold)
    published = runtime["coalitions"]["minimal"]
    for name in sorted({*computed, *published}):
        stated = published.get(name)
        ordered = None if stated is None else sorted(sorted(group) for group in stated)
        yield _check(f"coalitions/{name}", ordered, computed.get(name))


def report(
    accounting: dict[str, Any], mechanism: dict[str, Any], runtime: dict[str, Any] | None, **sharing: Any
) -> dict[str, Any]:
    """``sharing`` is weights, recipients and threshold, which the runtime record gives in prose."""
    checks = [*mechanism_checks(mechanism), *accounting_checks(accounting, mechanism)]
    if runtime is not None:
        checks += coalition_checks(runtime, **sharing)
    return {
        "checks": len(checks),
        "disagreements": [check for check in checks if not check["agrees"]],
        "scope": scope(accounting, runtime),
        "coalitions": "recalculated" if runtime is not None else "not_published",
        "not_shown": [
            "that the runtime adds this noise or keeps this account",
            "that every view is listed, or that a listed view is right",
            "what range limits, timing or the released model add to a coalition",
        ],
    }
