"""What an independently accepted result really cost, failures and reviews included."""

from collections.abc import Callable, Iterable
from typing import Any

from fzkml_common import ContractError, Ledger, Record, canonical, sha256

from .collect import ATTEMPT, CONFLICT, DISPOSITIONS, REVIEW, SUMMARY, record

STAGES = ("queue", "context", "inference", "worker", "verify")
UNITS = (
    "cpu_milliseconds", "peak_memory_bytes", "energy_millijoules", "input_tokens", "output_tokens",
    "cost_microunits",
)
STATES = ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT", "LIMIT_EXCEEDED")


def summarize(
    ledger: Ledger, planned: Iterable[tuple[str, int]], *, due: Iterable[tuple[str, str]], lost: int, confirm: Callable[[str, str], bool],
    now: str, name: str, task_class: str | None = None, configuration: str | None = None,
) -> Record:
    """Summarize the attempts that were ``planned``, whether or not they reported.

    ``planned`` comes from whoever started the work, such as the broker's receipts. A list made
    from the reports themselves would hide every report that got lost. ``due`` is the same for reviews:
    the run and review digest of every review that took place, from whoever ordered them.

    ``lost`` is the sum of ``Metrics.dropped`` of every reporter in this period. A lost report names
    no run, so a single one leaves the cost unknown.

    ``confirm(run, decision)`` must ask the independent verifier (#24) whether this decision is a
    PASS now, and whether it is about this run.

    ``configuration`` refuses the summary if any attempt ran on another model arm, or does not say.
    """
    expected_set = set(planned)
    expected = sorted(expected_set)
    runs = sorted({run for run, _ in expected})
    if type(lost) is not int or lost < 0:
        raise ContractError("schema_violation", "lost")
    reviews_due = {item for item in due if item[0] in runs}
    if len(expected) and any(attempt < 1 for _, attempt in expected):
        raise ContractError("schema_violation", "planned")
    disputed = {item["envelope"]["subject"]["id"] for item in ledger.history(CONFLICT)}
    attempts, evidence, missing_attempts, conflicts = [], [], 0, 0
    for run, number in expected:
        subject = f"{run}/{number}"
        found = ledger.head(ATTEMPT, subject)
        if subject in disputed:
            conflicts += 1
        elif found is None:
            missing_attempts += 1
        else:
            attempts.append(found["payload"])
            evidence.append(found["envelope"]["digest"])
    if task_class is not None and any(item["task_class"] != task_class for item in attempts):
        raise ContractError("mixed_cohort")
    arms = {item.get("serving", {}).get("configuration") for item in attempts}
    if configuration is not None and arms - {configuration}:
        raise ContractError("mixed_cohort")
    # A report nobody planned means that the plan is incomplete, and so is any cost based on it.
    unplanned = sum(
        item["payload"]["run"] in runs and (item["payload"]["run"], item["payload"]["attempt"]) not in expected_set
        for item in ledger.history(ATTEMPT)
    )
    reviews, reported = [], set()
    for item in ledger.history(REVIEW):
        about = (item["payload"]["run"], item["payload"]["review"])
        if about[0] not in runs:
            continue
        reported.add(about)
        if about not in reviews_due:
            unplanned += 1
        elif item["envelope"]["subject"]["id"] in disputed:
            conflicts += 1
        else:
            reviews.append(item["payload"])
            evidence.append(item["envelope"]["digest"])
    missing_reviews = len(reviews_due - reported)

    accepted = _accepted(runs, attempts, reviews, confirm)
    costs = [item["usage"]["cost_microunits"] for item in attempts]
    effort = [item["cost_microunits"] for item in reviews]
    bases = {cell["basis"] for cell in costs + effort}
    basis = next((item for item in ("missing", "estimated") if item in bases), "measured")
    if missing_attempts or missing_reviews or lost or unplanned or conflicts:
        basis = "missing"
    spent, reviewed = _total(costs), _total(effort)
    if not expected:
        status, basis = "EMPTY_COHORT", "missing"
    elif basis == "missing":
        status = "COST_INCOMPLETE"
    elif not accepted:
        status = "NO_ACCEPTED_RESULTS"
    else:
        status = "COMPLETE"
    missing = {
        **{name: _absent(item["stages"][name] for item in attempts) for name in STAGES},
        "inference_calls": _absent(item["inference_calls"] for item in attempts),
        **{name: _absent(item["usage"][name] for item in attempts) for name in UNITS},
        "review_seconds": _absent(item["seconds"] for item in reviews),
        "review_cost_microunits": _absent(effort),
    }
    alerts = {
        "conflicting_reports": conflicts > 0,
        "reports_missing": missing_attempts + missing_reviews + lost > 0,
        "unplanned_reports": unplanned > 0,
        "cost_missing": basis == "missing" and bool(expected),
        "no_accepted_results": bool(expected) and not accepted,
        "attempts_timed_out": any(item["state"] == "TIMED_OUT" for item in attempts),
    }
    whole = not (missing_attempts or missing_reviews or lost or unplanned or conflicts)
    serving = {} if not any("serving" in item for item in attempts) else {
        "serving": _serving(attempts, len(runs), accepted, whole),
    }
    details = {} if not any("disposition" in item for item in attempts) else {
        "dispositions": _dispositions(attempts),
        "cohort": sha256(canonical({"attempts": [list(pair) for pair in expected],
                                    "reviews": [list(pair) for pair in sorted(reviews_due)],
                                    "reports": sorted(evidence)})),
    }
    return record(ledger, SUMMARY, f"metrics:summary:{name}", {
        **serving,
        **details,
        "status": status, "task_class": task_class,
        "counts": {
            "runs": len(runs), "attempts": len(attempts), "retries": len(expected) - len(runs),
            "missing_attempts": missing_attempts, "conflicts": conflicts, "reviews": len(reviews),
            "missing_reviews": missing_reviews, "lost_reports": lost, "unplanned_reports": unplanned,
            "accepted": accepted,
        },
        "states": {state: sum(item["state"] == state for item in attempts) for state in STATES},
        "stages": {name: _spread(item["stages"][name] for item in attempts) for name in STAGES},
        "missing": missing,
        "review_seconds": _total(item["seconds"] for item in reviews),
        "cost": {
            "attempts_microunits": spent, "reviews_microunits": reviewed, "basis": basis,
            # Rounded up. Nothing divided by nothing is unknown, not free.
            "per_accepted_microunits": -(-(spent + reviewed) // accepted) if status == "COMPLETE" else None,
        },
        "alerts": sorted(name for name, raised in alerts.items() if raised),
    }, now, previous=ledger.head(SUMMARY, f"metrics:summary:{name}"))


def _dispositions(attempts: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    buckets = {label: {"attempts": 0, "known_cost_microunits": 0, "missing_costs": 0}
               for label in (*DISPOSITIONS, "unknown")}
    legacy = {"COMPLETED": "successful", "CANCELLED": "cancelled", "LIMIT_EXCEEDED": "limited"}
    for row in attempts:
        bucket = buckets[row.get("disposition", legacy.get(row["state"], "unknown"))]
        cost = row["usage"]["cost_microunits"]["value"]
        bucket["attempts"] += 1
        bucket["known_cost_microunits"] += cost or 0
        bucket["missing_costs"] += int(cost is None)
    return buckets


def _serving(attempts: list[dict[str, Any]], runs: int, accepted: int, whole: bool) -> dict[str, Any]:
    """What serving a model took. ``whole`` says that no report is missing, extra or disputed."""
    served = [item for item in attempts if "serving" in item]
    said = [item["serving"] for item in served]
    arms = {item.get("serving", {}).get("configuration") for item in attempts}
    tokens = [item["usage"][name] for item in attempts for name in ("input_tokens", "output_tokens")]
    bases = {cell["basis"] for cell in tokens} | (set() if whole else {"missing"})
    basis = next((item for item in ("missing", "estimated") if item in bases), "measured")
    used = {name: _total(item["usage"][f"{name}_tokens"] for item in attempts) for name in ("input", "output")}
    # Tokens and their time must come from the same attempts, or the rate describes neither.
    timed = [
        (item["usage"]["output_tokens"]["value"], item["serving"]["generation_milliseconds"]["value"]) for item in served
        if item["usage"]["output_tokens"]["value"] is not None and item["serving"]["generation_milliseconds"]["value"]
    ]
    cells = ("accelerator_memory_bytes", "load_milliseconds", "generation_milliseconds")
    return {
        "configuration": next(iter(arms)) if len(arms) == 1 else None,
        "starts": {kind: sum(item["start"] == kind for item in said) for kind in ("cold", "warm", "unknown")},
        "latency": {
            kind: _spread(item["stages"]["inference"] for item in served if item["serving"]["start"] == kind)
            for kind in ("cold", "warm")
        },
        "load": _spread(item["load_milliseconds"] for item in said if item["start"] == "cold"),
        "peak_memory_bytes": _peak(item["usage"]["peak_memory_bytes"] for item in attempts),
        "peak_accelerator_memory_bytes": _peak(item["accelerator_memory_bytes"] for item in said),
        "tokens": {
            **used, "basis": basis,
            "per_accepted": -(-sum(used.values()) // accepted) if accepted and basis != "missing" else None,
        },
        "throughput": {
            "count": len(timed),
            "output_tokens_per_1000_seconds": sum(made for made, _ in timed) * 1_000_000 // sum(took for _, took in timed),
        } if timed else None,
        "accepted_basis_points": accepted * 10_000 // runs if whole else None,
        "missing": {**{name: _absent(item[name] for item in said) for name in cells}, "serving": len(attempts) - len(served)},
    }


def _accepted(
    runs: list[str], attempts: list[dict[str, Any]], reviews: list[dict[str, Any]],
    confirm: Callable[[str, str], bool],
) -> int:
    """Runs with a completed attempt and a confirmed decision. One decision counts for one run."""
    finished = {item["run"] for item in attempts if item["state"] == "COMPLETED"}
    confirmed = {
        run: sorted(
            decision for decision in {item["decision"] for item in reviews if item["run"] == run} - {None}
            if confirm(run, decision) is True
        )
        for run in runs if run in finished
    }
    given: dict[str, str] = {}

    def give(run: str, tried: set[str]) -> bool:
        """Find a decision for this run, moving another run to its second choice if needed."""
        for decision in confirmed[run]:
            if decision not in tried:
                tried.add(decision)
                if decision not in given or give(given[decision], tried):
                    given[decision] = run
                    return True
        return False

    return sum(give(run, set()) for run in confirmed)


def _total(cells: Iterable[dict[str, Any]]) -> int:
    """What is known. Whoever shows it must also show how much is missing."""
    return sum(cell["value"] or 0 for cell in cells)


def _absent(cells: Iterable[dict[str, Any]]) -> int:
    return sum(cell["value"] is None for cell in cells)


def _peak(cells: Iterable[dict[str, Any]]) -> int | None:
    """The highest known value. With values missing, the real peak may be higher."""
    return max((cell["value"] for cell in cells if cell["value"] is not None), default=None)


def _spread(cells: Iterable[dict[str, Any]]) -> dict[str, int] | None:
    values = sorted(cell["value"] for cell in cells if cell["value"] is not None)
    if not values:
        return None

    def rank(percent: int) -> int:
        return int(values[-(-len(values) * percent // 100) - 1])

    return {"count": len(values), "median": rank(50), "p95": rank(95)}
