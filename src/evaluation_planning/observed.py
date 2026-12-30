"""Apply existing protocol thresholds to counted family outcomes, without granting readiness."""

from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, canonical, sha256
from scorecard import planning_protocol
from scorecard.confidence import supports
from scorecard.score import LEVELS

from .compare import interval
from .planner import METRICS, PRODUCTS, SOURCES, collapse, formal_proposal, sizes, thresholds


def evaluate(
    product: str, level: str, capability: str, metric: str, source: str,
    results: Iterable[tuple[str, str]], *, controls: Mapping[str, bool | None],
) -> dict[str, Any]:
    """Evaluate one stratum of task-level checks. A correct task means the metric condition was met.

    For a maximum adverse-event threshold, success means that the adverse event did not occur.
    Families stay in the denominator even if they contain abstentions or no response. Results
    are statistical evidence only; owner decisions and qualification still use the existing gates.
    """
    capabilities = formal_proposal()["capability_metrics"]
    if product not in PRODUCTS or level not in LEVELS or source not in SOURCES or capability not in capabilities:
        raise ContractError("unknown_stratum")
    cross_cutting = {"regression_free_acceptance", "human_intervention", "provenance_completeness"}
    if metric not in set(capabilities[capability]) | cross_cutting or metric not in set(METRICS) | cross_cutting:
        raise ContractError("metric_outside_capability")
    protocol = planning_protocol()
    mandatory = set(protocol["mandatory"])
    if set(controls) - mandatory or any(value is not None and type(value) is not bool for value in controls.values()):
        raise ContractError("unknown_control")
    states = {name: controls.get(name) for name in sorted(mandatory)}
    failed = sorted(name for name, state in states.items() if state is False)
    missing = sorted(name for name, state in states.items() if state is None)
    families = collapse(results)
    rule = thresholds().get(metric)
    confidence = protocol["confidence_percent"]
    if rule:
        floor = 100 - rule[level] if rule["direction"] == "max" else rule[level]
        required = sizes(floor, confidence) if 0 < floor < 100 else []
    else:
        floor, required = None, []
    units, good, ungraded = (families[name] for name in ("units", "good", "ungraded"))
    bound = interval(good, units, confidence) if units else None
    if failed:
        state = "control_failed"
    elif missing:
        state = "control_missing"
    elif rule is None:
        state = "threshold_missing"
    elif ungraded:
        state = "ungraded_families"
    elif not required:
        state = "threshold_requires_complete_population"
    elif not units or units < required[0]:
        state = "underpowered"
    elif not supports(good, units, floor, confidence):
        state = "threshold_not_demonstrated"
    elif source != "fresh":
        state = "non_evaluator_source"
    elif rule["status"] != "decided":
        state = "threshold_not_accepted"
    else:
        state = "statistical_threshold_met"
    return {
        "schema_version": "1.0.0", "protocol_sha256": sha256(canonical(protocol)),
        "product": product, "level": level, "capability": capability, "metric": metric, "source": source,
        "threshold": rule[level] if rule else None, "threshold_status": rule["status"] if rule else "missing",
        "success_floor_percent": floor, "confidence_percent": confidence, "minimum_families_by_failures": required,
        "families": families, "success_interval_basis_points": bound, "controls": states,
        "state": state, "grants": "nothing", "independent_acceptance": "NOT_OBTAINED",
    }
