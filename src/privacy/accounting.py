"""Releases, retries and the arithmetic of one differential privacy claim."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from fractions import Fraction
from typing import Any

from fzkml_common import ContractError
from fzkml_common.canonical import MAX_INTEGER

from .views import Case, Finding, everyone_in


def rational(value: dict[str, int]) -> Fraction:
    return Fraction(value["num"], value["den"])


def ratio(value: Fraction) -> dict[str, int]:
    if max(value.numerator, value.denominator) > MAX_INTEGER:
        raise ContractError("unsupported_number", "exact rational")
    return {"num": value.numerator, "den": value.denominator}


def log_ratio_upper(a: int, b: int, terms: int = 24) -> Fraction:
    """A rational upper bound on ln(b/a) for 0 < a < b, from the series of artanh."""
    z = Fraction(b - a, b + a)
    partial = 2 * sum((z ** (2 * k + 1) / (2 * k + 1) for k in range(terms)), Fraction(0))
    return partial + 2 * z ** (2 * terms + 1) / ((2 * terms + 1) * (1 - z * z))


def releases(case: Case) -> Iterator[Finding]:
    """Every delivery is a known release, to a declared audience, paid for before it happened."""
    claim = case["claim"]
    items = {item["id"]: item for item in case["items"]}
    views = {(view["observer"], view["item"]): view for view in case["views"]}
    reserved = {item["id"]: item for item in case["reservations"]}
    known: dict[tuple[str, str], set[str]] = defaultdict(set)
    paid: dict[str, set[tuple[str, str]]] = defaultdict(set)
    reached: set[tuple[str, str]] = set()
    for release in case["releases"]:
        if items[release["item"]]["class"] != "release":
            yield "release_class_mismatch", release["id"]
        known[release["item"], release["payload"]].update(release["audience"])
        reached |= {(observer, release["item"]) for observer in release["audience"]}
        for observer in sorted(set(release["audience"]) - set(claim["audience"])):
            yield "audience_changed", f"{release['id']}/{observer}"
        if claim["kind"] != "differential_privacy":
            continue
        reservation = reserved.get(release["reservation"] or "")
        if reservation is None:
            yield "unaccounted_release", release["id"]
            continue
        paid[reservation["id"]].add((release["item"], release["payload"]))
        if reservation["state"] != "released":
            yield "release_without_released_reservation", release["id"]
        if reservation["sequence"] >= release["sequence"]:
            yield "charged_after_release", release["id"]
    for key, payloads in sorted(paid.items()):
        # Sending the same bytes again is free. Different bytes are a second application.
        if len(payloads) > 1:
            yield "unaccounted_release", key
    for seen in case["observations"]:
        where = f"{seen['observer']}/{seen['item']}"
        view = views.get((seen["observer"], seen["item"]))
        if view and view["treatment"] == "not_visible":
            yield "undeclared_observation", where
        if items.get(seen["item"], {}).get("class") == "release":
            audience = known.get((seen["item"], seen["payload"]))
            if audience is None:
                yield "omitted_release", where
            elif seen["observer"] not in audience:
                yield "audience_changed", where
    if claim["kind"] == "none":
        return  # An observer table on its own has no ledger to compare with.
    for view in case["views"]:
        if (
            items.get(view["item"], {}).get("class") == "release"
            and view["treatment"] != "not_visible"
            and (view["observer"], view["item"]) not in reached
        ):
            # A coalition receives through its members.
            members = everyone_in(case, view["observer"])
            if not any((member, view["item"]) in reached for member in members):
                yield "omitted_release", f"{view['observer']}/{view['item']}"


def retries(case: Case) -> Iterator[Finding]:
    """One charged reservation per attempt, counted against what the transcript shows."""
    attempts: dict[str, list[tuple[int, int]]] = defaultdict(list)
    accountant = case["claim"]["accountant"]
    entropy: set[str] = set()
    for item in case["reservations"]:
        attempts[item["round"]].append((item["attempt"], item["sequence"]))
        if rational(item["delta"]) >= 1:
            yield "invalid_delta", item["id"]
        if accountant:
            due = accountant["epsilon_per_application"], accountant["delta_per_application"]
            if any(rational(item[k]) < rational(v) for k, v in zip(("epsilon", "delta"), due, strict=True)):
                code = "aborted_charge_refunded" if item["state"] == "aborted" else "undercharged"
                yield code, item["id"]
        if item["entropy"] in entropy:
            yield "entropy_reused", item["id"]
        entropy.add(item["entropy"])
    rounds = {item["id"]: item["attempts"] for item in case["rounds"]}
    for key in sorted(attempts.keys() - rounds.keys()):
        yield "unknown_round", key
    for key, tried in sorted(rounds.items()):
        observed = sorted(attempts[key])
        if len(observed) != tried or any(number != expected for expected, (number, _) in enumerate(observed, 1)):
            yield "unaccounted_retry", key
        if any(earlier[1] >= later[1] for earlier, later in zip(observed, observed[1:])):
            yield "retry_order_invalid", key


def spent(case: Case) -> tuple[Fraction, Fraction]:
    """Basic composition over every reservation, released or not."""
    epsilon = sum((rational(item["epsilon"]) for item in case["reservations"]), Fraction(0))
    delta = sum((rational(item["delta"]) for item in case["reservations"]), Fraction(0))
    return epsilon, delta


def mechanism(case: Case) -> Iterator[Finding]:
    """Contradictions inside the mechanism, and between it, the accountant and the claim."""
    claim = case["claim"]
    m: dict[str, Any] = claim["mechanism"]
    a: dict[str, Any] = claim["accountant"]
    noise, sampling = m["noise"], m["sampling"]
    for name, sample in (("mechanism", sampling), ("accountant", a["sampling"])):
        rate = sample["rate"]
        if (sample["scheme"] == "none") != (rate is None):
            yield "inconsistent_sampling", f"{name}/rate"
        elif rate is not None and not 0 < rational(rate) <= 1:
            yield "inconsistent_sampling", f"{name}/rate"
        if sample["scheme"] != "none" and not sample["secret"]:
            yield "amplification_unsupported", name
    if a["sampling"] != sampling:
        yield "inconsistent_sampling", "accountant"
    if m["participation"]["cohort"] == "fixed" and sampling["scheme"] != "none":
        yield "inconsistent_sampling", "participation"
    if len({m["adjacency"], m["sensitivity"]["adjacency"], a["adjacency"]}) > 1:
        yield "inconsistent_adjacency", "mechanism"
    if m["adjacency"] == "add_remove" and m["participation"]["cohort"] == "fixed":
        yield "inconsistent_adjacency", "participation"
    if m["max_contributions"] is None:
        yield "contributions_not_bounded", m["unit"]
    if m["sensitivity"]["derivation"] is None:
        yield "sensitivity_not_derived", "sensitivity"
    if m["clipping"]["enforced_by"] in ("assumed", "none") or m["clipping"]["bound"] is None:
        yield "clipping_not_enforced", "clipping"
    sensitivity = m["sensitivity"]["value"]
    if case.get("sensitivity_scope") == "synthetic_l1_clipped_integer_sum":
        if sampling["scheme"] != "none":
            yield "amplification_unsupported", "sensitivity_scope"
        bound, contributions = m["clipping"]["bound"], m["max_contributions"]
        if bound is not None and contributions is not None:
            # Add/remove changes at most one bounded set of contributions; replace-one changes two.
            minimum = bound * contributions * (2 if m["adjacency"] == "replace_one" else 1)
            if sensitivity < minimum:
                yield "sensitivity_understated", "sensitivity"
            sensitivity = max(sensitivity, minimum)
    if noise["calibrated_to"] < sensitivity:
        yield "noise_undercalibrated", "noise"
    if noise["truncated"]:
        yield "noise_support_truncated", "noise"
    if noise["arithmetic"] in ("wrapping", "floating_point"):
        yield "finite_arithmetic_unsupported", "noise"
    if noise["family"] != "discrete_laplace" or a["composition"] != "basic":
        yield "theorem_not_modelled", noise["family"]
    elif noise["a"] >= noise["b"]:
        yield "noise_parameters", "noise"
    else:
        need = sensitivity * log_ratio_upper(noise["a"], noise["b"])
        if rational(a["epsilon_per_application"]) < need:
            yield "epsilon_below_mechanism", "accountant"
    if noise["added_by"] in _with_members(case):
        yield "noise_adder_claimed", noise["added_by"]
    clean = {item["id"] for item in case["items"] if item["class"] == "clean"}
    if not any(
        view["observer"] == noise["added_by"]
        and view["item"] in clean
        and view["treatment"] == "explicitly_unprotected"
        for view in case["views"]
    ):
        yield "noise_adder_view_understated", noise["added_by"]
    if m["entropy"]["source"] in ("public_seed", "unspecified"):
        yield "entropy_not_secret", "entropy"
    if m["entropy"]["honest_shares"] == 0:
        yield "no_honest_noise", "entropy"
    if m["entropy"]["redraw"]:
        yield "noise_redrawn", "entropy"
    if a["timing"] != "reservation":
        yield "charged_after_release", "accountant"
    if m["abort"]["depends_on_private_data"]:
        for observer in sorted(set(m["abort"]["visible_to"]) & _with_members(case)):
            yield "data_dependent_abort", observer
    epsilon, delta = spent(case)
    for label, amount in (("accountant_application", a["delta_per_application"]), ("accountant_budget", a["delta_budget"]),
                          ("claim", claim["delta"])):
        if amount is not None and rational(amount) >= 1:
            yield "invalid_delta", label
    if delta >= 1:
        yield "invalid_delta", "composition"
    if epsilon > rational(a["epsilon_budget"]) or delta > rational(a["delta_budget"]):
        yield "budget_exceeded", "accountant"
    if claim["epsilon"] is None or claim["delta"] is None:
        yield "claim_without_parameters", "claim"
    elif epsilon > rational(claim["epsilon"]) or delta > rational(claim["delta"]):
        yield "claim_below_spend", "claim"


def _with_members(case: Case) -> set[str]:
    return {
        person for observer in case["claim"]["observers"] for person in everyone_in(case, observer)
    }
