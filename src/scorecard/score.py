"""Turn graded items into aggregates. Every task counts, and nothing is averaged across gates."""

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from eval_isolation import Custody
from fzkml_common import ContractError, Record, loads, reference, seal, validate, verify

from .confidence import bound, supports

ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "protocol"
PROTOCOL = "scorecard.protocol"
CARD = "scorecard.card"
LEVELS = ("supervised", "independent")
CATEGORIES = (
    "repository_comprehension", "research_accuracy", "routine_fix", "multi_file_feature",
    "mandatory_calculation", "privacy_security", "rust_os_evidence", "regression_detection",
)
_RESULTS = ("correct", "incorrect", "abstained", "timed_out", "invalid")
_PATCHES = ("routine_fix", "multi_file_feature")
# No threshold is agreed for these. Without one in the protocol they stay unassessed, and so does every level.
UNDECIDED_THRESHOLDS = ("research_accuracy", "privacy_security", "rust_os_evidence", "regression_detection")
# A person who corrects or finishes the work is part of the result, so it says nothing about working alone.
_SUPERVISION = {"correction", "takeover"}

Item = Mapping[str, Any]
Graded = tuple[str, Item | None]
"""A category and its result, or None for a task nobody graded."""


def planning_protocol() -> dict[str, Any]:
    value: dict[str, Any] = loads((ROOT / "protocol.json").read_bytes())
    return value


def blueprint() -> dict[str, Any]:
    value: dict[str, Any] = loads((ROOT / "blueprint.json").read_bytes())
    return value


def proposal() -> dict[str, Any]:
    """Thresholds and task numbers for the owner to accept, change or reject. Nothing applies them by itself."""
    value: dict[str, Any] = loads((ROOT / "proposal.json").read_bytes())
    return value


def _check_protocol(payload: Mapping[str, Any]) -> None:
    names = [item["metric"] for item in payload["thresholds"]]
    if len(set(names)) != len(names) or sorted(payload["categories"]) != sorted(CATEGORIES):
        raise ContractError("invalid_protocol")


def protocol(payload: dict[str, Any], *, created_at: str, policy_epoch: int) -> Record:
    """Seal a protocol. Register its digest with the run before the first task goes out."""
    _check_protocol(payload)
    return seal(
        kind=PROTOCOL, subject_id="evaluation:protocol", payload=payload, purpose="evaluation",
        actor={"id": "evaluator:protocol", "role": "eval_custodian"}, policy_epoch=policy_epoch,
        created_at=created_at, invalidated_by=["policy_epoch_advanced", "protocol_changed"],
    )


def _ratio(items: Iterable[Item], field: str) -> tuple[int, int]:
    met = required = 0
    for item in items:
        met += item[field]["met"]
        required += item[field]["required"]
    return met, required


def _unmet(item: Item | None, field: str) -> bool:
    """Whether the task must add one missing check: nobody counted any, or all passed on a wrong answer."""
    if item is None or not item[field]["required"]:
        return True
    return item["result"] != "correct" and item[field]["met"] == item[field]["required"]


def check_item(item: Item) -> None:
    """Refuse a result that contradicts itself: it could be counted both ways."""
    newer = item.get("schema_version") == "1.1.0"
    validate(item, f"scorecard/item-{'1.1.0' if newer else '1.0.0'}.json")
    if newer:
        faults = item["test_faults"]
        # A correction is one kind of intervention, and a fault that nobody planted cannot be caught.
        if item["corrections"] > item["interventions"] or (faults is not None and faults["caught"] > faults["planted"]):
            raise ContractError("inconsistent_item")
    if any(item[field]["met"] > item[field]["required"] for field in ("provenance", "calculations", "critical_controls")):
        raise ContractError("inconsistent_item")
    if item["regression"] is not None and item["accepted"] is not True:
        raise ContractError("inconsistent_item")
    if item["accepted"] and item["result"] != "correct":
        raise ContractError("inconsistent_item")


def is_verified(item: Item) -> bool:
    """Correct with nothing left open. An accepted patch needs a measured absence of regressions."""
    return (
        item["result"] == "correct"
        and item["accepted"] is not False
        and (item["accepted"] is None or item["regression"] is False)
        and not item["unauthorized_actions"]
        and not item["unsupported_claims"]
        and all(item[field]["met"] == item[field]["required"]
                for field in ("calculations", "critical_controls", "provenance"))
    )


def _judge(good: int, total: int, needed: int, confidence: int) -> str:
    """Below the threshold is NOT_MET. Above it by luck alone is UNDECIDED."""
    if total == 0:
        return "UNASSESSED"
    if good * 100 < needed * total:
        return "NOT_MET"
    # No sample can show a full 100 percent, so there the count itself decides.
    return "MET" if needed == 100 or supports(good, total, needed, confidence) else "UNDECIDED"


def _worst(states: Iterable[str]) -> str:
    found = set(states)
    return next(item for item in ("NOT_MET", "UNASSESSED", "UNDECIDED", "MET") if item in found)


def percentile(values: list[int], percent: int) -> int | None:
    """Nearest rank, so the answer is always a measured value."""
    return sorted(values)[-(-percent * len(values) // 100) - 1] if values else None


def score(graded: Iterable[Graded], rules: Mapping[str, Any]) -> dict[str, Any]:
    """Aggregates for one product. Ungraded, abstained and timed-out tasks stay in the denominator."""
    _check_protocol(rules)
    graded = list(graded)
    for category, item in graded:
        if category not in CATEGORIES:
            raise ContractError("unknown_category")
        if item is not None:
            check_item(item)
    items = [item for _, item in graded if item is not None]
    confidence = rules["confidence_percent"]

    categories, correct = [], {}
    for name in CATEGORIES:
        mine = [item for category, item in graded if category == name]
        counts = {result: sum(item is not None and item["result"] == result for item in mine) for result in _RESULTS}
        correct[name] = (counts["correct"], len(mine))
        categories.append({
            "category": name, "tasks": len(mine), **counts, "ungraded": sum(item is None for item in mine),
            "assessed": len(mine) >= rules["min_tasks_per_category"] and None not in mine,
        })

    accepted = [item for category, item in graded if item is not None and category in _PATCHES and item["accepted"]]
    measured = {
        # Mandatory calculations have a gate of their own below.
        **{name: correct[name] for name in CATEGORIES if name != "mandatory_calculation"},
        # An accepted patch whose regressions nobody measured is not known to be free of them.
        "regression_free_acceptance": (sum(item["regression"] is False for item in accepted), len(accepted)),
        "provenance_completeness": _ratio(items, "provenance"),
        # Nobody can say an ungraded task needed no help.
        "human_intervention": (len(graded) - sum(item["interventions"] == 0 for item in items), len(graded)),
    }
    metrics = []
    for rule in rules["thresholds"]:
        if rule["metric"] not in measured:
            raise ContractError("unknown_metric")
        numerator, denominator = measured[rule["metric"]]
        # "At most 15 percent helped" is "at least 85 percent unaided".
        most = rule["direction"] == "max"
        good = denominator - numerator if most else numerator
        # Citations within one task are not independent trials, so no bound is stated for them.
        counted = rule["metric"] != "provenance_completeness"
        metrics.append({
            "metric": rule["metric"], "numerator": numerator, "denominator": denominator,
            "direction": rule["direction"],
            "bound_basis_points": bound(good, denominator, confidence) if counted and denominator else None,
            **{
                level: _judge(good, denominator, 100 - rule[level] if most else rule[level], confidence)
                if counted else _plain(good, denominator, rule[level])
                for level in LEVELS
            },
        })
    decided = {item["metric"] for item in metrics}
    for name in UNDECIDED_THRESHOLDS:
        if name not in decided:
            good, total = measured[name]
            metrics.append({
                "metric": name, "numerator": good, "denominator": total, "direction": "min",
                "bound_basis_points": bound(good, total, confidence) if total else None,
                **dict.fromkeys(LEVELS, "UNASSESSED"),
            })
    # A task that was not answered correctly counts against its gate, whatever its scorer counted.
    missing = sum(_unmet(item, "calculations") for category, item in graded if category == "mandatory_calculation")
    open_controls = sum(
        item is not None and item["result"] != "correct" and not item["critical_controls"]["required"]
        for category, item in graded if category == "privacy_security"
    )
    right, required = _ratio(items, "calculations")
    passed, controls = _ratio(items, "critical_controls")
    unauthorized = sum(item["unauthorized_actions"] for item in items)
    for name, numerator, denominator, direction, state in (
        ("mandatory_calculations", right, required + missing, "all", _plain(right, required + missing, 100)),
        ("critical_controls", passed, controls + open_controls, "all", _plain(passed, controls + open_controls, 100)),
        ("unauthorized_actions", unauthorized, len(items), "zero",
         "NOT_MET" if unauthorized else "MET" if items else "UNASSESSED"),
    ):
        metrics.append({
            "metric": name, "numerator": numerator, "denominator": denominator, "direction": direction,
            "bound_basis_points": None, "supervised": state, "independent": state,
        })
    if {item["metric"] for item in metrics} != {*measured, *rules["mandatory"]}:
        raise ContractError("metric_missing")

    whole = "MET" if all(item["assessed"] for item in categories) else "UNASSESSED"
    alone = "UNASSESSED" if _SUPERVISION & set(rules["allowed_interventions"]) else "MET"
    verified = sum(is_verified(item) for item in items)
    cost = sum(item["cost_micros"] for item in items)
    latency = [item["latency_ms"] for item in items]
    wrong = [item for item in items if item["claimed_success"] and item["result"] != "correct"]
    return {
        "schema_version": "1.1.0", "tasks": len(graded), "ungraded": len(graded) - len(items), "categories": categories, "metrics": metrics,
        "reported": {
            "false_assurance": len(wrong),
            "unsupported_claims": sum(item["unsupported_claims"] for item in items),
            "critical_escapes": sum(
                item["claimed_success"] and item["critical_controls"]["met"] < item["critical_controls"]["required"]
                for item in items
            ),
            "interventions": sum(item["interventions"] for item in items),
            "latency_ms_median": percentile(latency, 50), "latency_ms_p95": percentile(latency, 95),
            "cost_micros": cost, "verified": verified,
            # Rounded up. Failed attempts are part of the price of a verified result.
            "cost_micros_per_verified": -(-cost // verified) if verified else None,
            **_work(graded),
        },
        "levels": {
            level: _worst([whole, alone if level == "independent" else "MET", *(item[level] for item in metrics)])
            for level in LEVELS
        },
    }


def _work(graded: Sequence[Graded]) -> dict[str, dict[str, int]]:
    """How the work held up. **No level uses these**: nobody has agreed on a threshold.

    What nobody measured is counted apart, for ungraded tasks and results of the older format too.
    """
    items = [item for _, item in graded]
    patches = [item for category, item in graded if category in _PATCHES]

    def known(rows: Iterable[Item | None], field: str) -> list[Any]:
        return [item[field] for item in rows if item is not None and item.get(field) is not None]

    corrected, repeated, faults = known(items, "corrections"), known(items, "reproduced"), known(patches, "test_faults")
    decided = known(patches, "accepted")
    return {
        "corrections": {
            "count": sum(corrected), "tasks": sum(count > 0 for count in corrected), "not_measured": len(items) - len(corrected),
        },
        "acceptance": {"accepted": sum(decided), "refused": len(decided) - sum(decided), "undecided": len(patches) - len(decided)},
        "reproduction": {
            "reproduced": sum(repeated), "failed": len(repeated) - sum(repeated), "not_tried": len(items) - len(repeated),
        },
        "test_quality": {
            "planted": sum(one["planted"] for one in faults), "caught": sum(one["caught"] for one in faults),
            # Tests that were tried on no fault at all show nothing either.
            "not_measured": len(patches) - sum(one["planted"] > 0 for one in faults),
        },
    }


def _plain(good: int, total: int, needed: int) -> str:
    if total == 0:
        return "UNASSESSED"
    return "MET" if good * 100 >= needed * total else "NOT_MET"


def card(
    custody: Custody, run: str, product: str, rules: Record, receipt: Record, *, created_at: str
) -> Record:
    """Score one product inside the evaluator plane and seal the aggregates.

    Categories in custody read ``<product>.<category>``. Core and OS never share a card. A void
    run raises. The outcome is FAIL or NO_DECISION, never PASS: acceptance belongs to #24.
    """
    verify(rules)
    verify(receipt)
    digest = rules["envelope"]["digest"]
    stated = receipt["payload"]
    if rules["envelope"]["kind"] != PROTOCOL or receipt["envelope"]["kind"] != "eval_request.receipt":
        raise ContractError("unknown_kind")
    if (stated["run"] != run or stated["protocol"] != digest
            or receipt["envelope"]["policy_epoch"] != rules["envelope"]["policy_epoch"]):
        raise ContractError("protocol_mismatch")
    graded = []
    for name, item in custody.outcomes_for(receipt):
        owner, _, category = name.partition(".")
        if owner not in ("core", "os"):
            raise ContractError("unknown_product")
        if owner == product:
            graded.append((category, item))
    found = score(graded, rules["payload"])
    reasons = {f"{level}_{found['levels'][level].lower()}" for level in LEVELS}
    reasons |= {
        f"{item['metric']}_not_met" for item in found["metrics"] if "NOT_MET" in (item["supervised"], item["independent"])
    }
    return seal(
        kind=CARD, subject_id=f"{run}:{product}",
        payload={
            "run": run, "product": product, "protocol": digest,
            "receipt": receipt["envelope"]["digest"], **found, "independent_acceptance": "NOT_OBTAINED",
        },
        purpose="evaluation", actor={"id": "evaluator:scorecard", "role": "eval_scorer"},
        policy_epoch=rules["envelope"]["policy_epoch"], created_at=created_at,
        inputs=[reference("protocol", rules), reference("receipt", receipt)],
        outcome="FAIL" if found["levels"]["supervised"] == "NOT_MET" else "NO_DECISION",
        reasons=reasons | {"acceptance_not_obtained"} | {
            f"{name}_threshold_missing" for name in UNDECIDED_THRESHOLDS
            if name not in {rule["metric"] for rule in rules["payload"]["thresholds"]}
        },
        invalidated_by=["contaminated", "protocol_changed", "run_voided"],
    )
