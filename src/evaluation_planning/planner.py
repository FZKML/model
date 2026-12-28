"""Say what a planned set of tasks could show, before anyone writes a task. It grants and scores nothing."""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError
from scorecard import planning_protocol, proposal
from scorecard.confidence import smallest_sample
from scorecard.score import CATEGORIES, LEVELS

PRODUCTS = ("core", "os")
SOURCES = ("fresh", "practice", "exposed")
FORMAL = ("formal_checked_statement", "formal_assumptions", "formal_correspondence", "formal_unsupported_claims")
PATCHES = ("routine_fix", "multi_file_feature")
RESULTS = ("correct", "incorrect", "abstained", "null", "ungraded")
METRICS = (*(name for name in CATEGORIES if name != "mandatory_calculation"), *FORMAL, "regression_free_acceptance", "human_intervention")
_ERRORS = 3  # The most failures for which a size is given.


def formal_proposal() -> dict[str, Any]:
    """Thresholds for formal methods. Nobody accepted them."""
    found: dict[str, Any] = json.loads((Path(__file__).parent / "proposal.json").read_bytes())
    return found


def thresholds() -> dict[str, dict[str, Any]]:
    """Every threshold with who stands behind it: ``decided`` ones are in the protocol, the rest are ``proposed``."""
    found = {rule["metric"]: {**rule, "status": "proposed"} for rule in (*proposal()["thresholds"], *formal_proposal()["thresholds"])}
    found |= {rule["metric"]: {**rule, "status": "decided"} for rule in planning_protocol()["thresholds"]}
    return found


def sizes(percent: int, confidence: int) -> list[int]:
    """Independent units needed with 0, 1, 2 and 3 failures."""
    if not 0 < percent < 100:
        raise ContractError("no_sample_shows_this")
    return [smallest_sample(percent, confidence, failures) for failures in range(_ERRORS + 1)]


def assess(
    cells: Iterable[Mapping[str, Any]],
    *,
    budget_tasks: int | None = None,
    minutes_per_task: int | None = None,
    rules: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Judge a plan for each product, level and metric alone. Nothing is pooled or averaged.

    A cell is ``{product, metric, capability, source, families, tasks}``. A family is a group of tasks that share a
    template, a repository change or an author's idea. **Only families count as units**, because tasks of one family
    succeed and fail together. Practice and exposed tasks never count.
    """
    rules = thresholds() if rules is None else rules
    confidence = planning_protocol()["confidence_percent"]
    units: dict[tuple[str, str], int] = defaultdict(int)
    covered: dict[tuple[str, str, str], int] = defaultdict(int)
    known = {name for name in CATEGORIES} | set(FORMAL)
    capabilities = formal_proposal()["capabilities"]
    seen: set[tuple[str, ...]] = set()
    tasks = {source: 0 for source in SOURCES}
    for cell in cells:
        key = (cell["product"], cell["metric"], cell["capability"], cell["source"])
        if cell["product"] not in PRODUCTS or cell["metric"] not in known or cell["source"] not in SOURCES or (
            cell["capability"] not in capabilities
        ):
            raise ContractError("unknown_cell")
        if key in seen:
            raise ContractError("cell_repeated")
        if not 0 <= cell["families"] <= cell["tasks"] or (cell["tasks"] and not cell["families"]):
            raise ContractError("invalid_family_count")
        seen.add(key)
        tasks[cell["source"]] += cell["tasks"]
        if cell["source"] == "fresh":
            units[cell["product"], cell["metric"]] += cell["families"]
            covered[cell["product"], cell["capability"], cell["metric"]] += cell["families"]
    for product in PRODUCTS:
        units[product, "regression_free_acceptance"] = sum(units[product, name] for name in PATCHES)
        units[product, "human_intervention"] = sum(units[product, name] for name in known)
    rows = [
        _row(product, level, metric, units[product, metric], rules.get(metric), confidence)
        for product in PRODUCTS for level in LEVELS for metric in METRICS
    ]
    verdicts = [
        {"product": product, "level": level, **_level([row for row in rows if (row["product"], row["level"]) == (product, level)])}
        for product in PRODUCTS for level in LEVELS
    ]
    planned = sum(tasks.values())
    return {
        "schema_version": "1.0.0",
        "confidence_percent": confidence,
        "rows": rows,
        "levels": verdicts,
        "all_or_none": sorted(planning_protocol()["mandatory"]),
        "capabilities": [
            _capability(product, level, name, covered, rules, confidence)
            for product in PRODUCTS for level in LEVELS for name in capabilities
        ],
        "tasks": tasks,
        "budget": {
            "tasks": budget_tasks,
            "within": None if budget_tasks is None else planned <= budget_tasks,
            "grading_minutes": None if minutes_per_task is None else planned * minutes_per_task,
        },
        "grants": "nothing",
    }


def _capability(
    product: str, level: str, name: str, covered: Mapping[tuple[str, str, str], int], rules: Mapping[str, Mapping[str, Any]],
    confidence: int,
) -> dict[str, Any]:
    """A capability is judged on its own families. What another capability did under the same metric does not help."""
    rows = [
        _row(product, level, metric, covered.get((product, name, metric), 0), rules.get(metric), confidence)
        for metric in formal_proposal()["capability_metrics"][name]
    ]
    return {
        "product": product, "level": level, "name": name, "state": _level(rows)["state"],
        "metrics": [{"metric": row["metric"], "units": row["units"], "needed": row["needed"][:1], "state": row["state"]} for row in rows],
    }


def _row(product: str, level: str, metric: str, units: int, rule: Mapping[str, Any] | None, confidence: int) -> dict[str, Any]:
    row = {"product": product, "level": level, "metric": metric, "units": units, "threshold": None, "threshold_status": "missing", "needed": []}
    if rule is None:
        return row | {"state": "threshold_missing"}
    percent = 100 - rule[level] if rule["direction"] == "max" else rule[level]
    needed = sizes(percent, confidence)
    if units == 0:
        state = "empty"
    elif units < needed[0]:
        state = "underpowered"
    else:
        state = "only_without_failure" if units < needed[1] else "possible"
    return row | {"threshold": rule[level], "threshold_status": rule["status"], "needed": needed, "state": state}


def _level(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The worst row decides. A level that rests on a proposed threshold waits for the owner."""
    short = [row["metric"] for row in rows if row["state"] in ("threshold_missing", "empty", "underpowered")]
    waiting = [row["metric"] for row in rows if row["threshold_status"] != "decided"]
    state = "cannot_be_shown" if short else "threshold_not_accepted" if waiting else "can_be_shown"
    return {"state": state, "short": short, "not_accepted": waiting}


def allocate(level: str, failures: int = 0, rules: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, int]:
    """The fewest families for one product and level, with this many failures allowed in each metric.

    The patches have to satisfy three thresholds at once, so what is missing is added to the routine fixes.
    """
    rules = thresholds() if rules is None else rules
    if level not in LEVELS or not 0 <= failures <= _ERRORS:
        raise ContractError("unknown_level")
    if set(METRICS) - set(rules):
        raise ContractError("threshold_missing")
    confidence = planning_protocol()["confidence_percent"]

    def need(metric: str) -> int:
        rule = rules[metric]
        return sizes(100 - rule[level] if rule["direction"] == "max" else rule[level], confidence)[failures]

    plan = {name: need(name) for name in (*CATEGORIES, *FORMAL) if name != "mandatory_calculation"}
    plan["routine_fix"] += max(0, need("regression_free_acceptance") - sum(plan[name] for name in PATCHES))
    plan["routine_fix"] += max(0, need("human_intervention") - sum(plan.values()))
    return plan


def capability_families(level: str, failures: int = 0, rules: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, dict[str, int]]:
    """The families that each capability needs for one product, if a claim is to be made for it alone."""
    rules = thresholds() if rules is None else rules
    if level not in LEVELS or not 0 <= failures <= _ERRORS:
        raise ContractError("unknown_level")
    confidence = planning_protocol()["confidence_percent"]
    found: dict[str, dict[str, int]] = {}
    for name, metrics in formal_proposal()["capability_metrics"].items():
        if set(metrics) - set(rules):
            raise ContractError("threshold_missing")
        found[name] = {metric: sizes(rules[metric][level], confidence)[failures] for metric in metrics}
    return found


def stages(level: str, budgets: Iterable[int], rules: Mapping[str, Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    """What each budget buys, in families for one product. **The targets stay the same**; only what can be shown shrinks.

    A budget that is too small for the level is spent on whole metrics, the cheapest first, because half a metric shows
    nothing. Metrics that need families of several kinds come last, together with the level itself.
    """
    plans = [allocate(level, failures, rules) for failures in range(_ERRORS + 1)]
    rows = []
    for budget in sorted(set(budgets)):
        if budget < 0:
            raise ContractError("invalid_budget")
        fits = [failures for failures, plan in enumerate(plans) if sum(plan.values()) <= budget]
        shown, left = [], budget
        for metric, count in sorted(plans[0].items(), key=lambda item: (item[1], item[0])):
            if count <= left:
                shown.append(metric)
                left -= count
        rows.append({
            "budget": budget, "level": level, "state": "whole_level" if fits else "some_metrics" if shown else "nothing",
            "failures_allowed": max(fits) if fits else None, "metrics": sorted(plans[0]) if fits else sorted(shown),
            "missing": max(0, sum(plans[0].values()) - budget),
        })
    return rows


def collapse(results: Iterable[tuple[str, str]]) -> dict[str, int]:
    """Turn task results, as (family, result), into independent units.

    A family succeeds only if each of its tasks is correct. An abstention or an empty result is not correct. One
    ungraded task leaves its family open, unless another task failed already.
    """
    families: dict[str, set[str]] = defaultdict(set)
    for family, result in results:
        if result not in RESULTS:
            raise ContractError("unknown_result")
        families[family].add(result)
    bad = {"incorrect", "abstained", "null"}
    failed = sum(bool(found & bad) for found in families.values())
    open_ = sum("ungraded" in found and not found & bad for found in families.values())
    return {"units": len(families), "good": len(families) - failed - open_, "failed": failed, "ungraded": open_}
