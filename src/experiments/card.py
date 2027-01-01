"""Analyse paired runs exactly as registered, and list everything that did not count."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from fractions import Fraction
from typing import Any

from fzkml_common import (
    ContractError, Record, parse_time, payload_digest, reference, seal, validate, verify,
)

from .overlap import Membership, assess
from .registration import amendments, design_problems
from .statistics import interval

Payload = dict[str, Any]
Scope = tuple[str, str]
STAGES = ("eligible", "invited", "completed", "verified", "accepted", "released")
ALL: Scope = ("all", "")
# Signs that somebody may have chosen among results. Only a loss survives them as a finding.
SELECTIVE = {
    "attempt_omitted", "depends_on_removed_runs", "exclusion_not_registered", "repeated_after_success",
    "run_aborted_by_operator",
}


def _scopes(item: Payload) -> dict[Scope, int]:
    """Test records behind each scope that every run must report."""
    found: dict[Scope, int] = defaultdict(int)
    for cell in item["cells"]:
        if cell["split"] == "test":
            for scope in (ALL, ("site", cell["site"]), ("subgroup", cell["subgroup"])):
                found[scope] += cell["records"]
    return dict(found)


def _check_run(run: Payload, item: Payload) -> None:
    validate(run, "experiment/run-1.0.0.json")
    if run["arm"] not in {arm["id"] for arm in item["arms"]}:
        raise ContractError("unknown_arm")
    if parse_time(run["finished_at"]) < parse_time(run["started_at"]):
        raise ContractError("invalid_interval")
    if (run["status"] == "completed") != (run["failure"] is None):
        raise ContractError("failure_mismatch")
    if run["status"] != "completed" and run["results"]:
        raise ContractError("results_from_unfinished_run")
    counts = [run["clients"][stage] for stage in STAGES]
    if counts != sorted(counts, reverse=True):
        raise ContractError("client_counts_mismatch", "a later stage cannot hold more clients")
    for entry in run["results"]:
        if (entry["scope"]["kind"] == "all") != (entry["scope"]["id"] is None):
            raise ContractError("scope_mismatch")


def _reasons(run: Payload, item: Payload, this: str, scopes: dict[Scope, int], at: str) -> set[str]:
    """Why a completed run cannot be used."""
    found = set()
    cells = {split: {c["id"] for c in item["cells"] if c["split"] == split} for split in ("train", "validation", "test")}
    trained, evaluated = set(run["trained_cells"]), set(run["evaluated_cells"])
    if run["registration"] != this:
        found.add("registration_changed")
    fixed = [item["registered_at"], *([item["approval"]["at"]] if item["approval"] else ())]
    if any(parse_time(run["started_at"]) <= parse_time(moment) for moment in fixed):
        found.add("run_precedes_registration")
    if parse_time(run["finished_at"]) > parse_time(at):
        found.add("run_in_the_future")
    if run["seed"] not in item["analysis"]["seeds"]:
        found.add("seed_not_registered")
    if run["attempt"] > item["analysis"]["maximum_attempts"]:
        found.add("too_many_attempts")
    if trained & (cells["test"] | cells["validation"]):
        found.add("trained_on_holdout")
    if not trained or trained - cells["train"] - cells["test"] - cells["validation"]:
        found.add("training_population_mismatch")
    if evaluated != cells["test"]:
        found.add("evaluation_population_mismatch")
    if run["cost"]["seconds"] > item["budget"]["seconds"] or run["cost"]["bytes"] > item["budget"]["bytes"]:
        found.add("budget_exceeded")

    names = {entry["id"] for entry in item["endpoints"]}
    seen = set()
    for entry in run["results"]:
        scope = (entry["scope"]["kind"], entry["scope"]["id"] or "")
        key = (entry["endpoint"], scope)
        if entry["endpoint"] not in names:
            found.add("endpoint_not_registered")
        elif scope not in scopes:
            found.add("scope_not_registered")
        elif entry["records"] != scopes[scope]:
            found.add("denominator_mismatch")
        if key in seen:
            found.add("result_repeated")
        seen.add(key)
    for scope in scopes:
        if any((name, scope) not in seen for name in names):
            found.add({"all": "endpoint_omitted", "site": "site_omitted", "subgroup": "subgroup_omitted"}[scope[0]])
    return found


def _ratio(value: Fraction | None) -> dict[str, int] | None:
    return None if value is None else {"num": value.numerator, "den": value.denominator}


def analyse(
    item: Payload,
    runs: Sequence[Payload],
    *,
    at: str,
    withdrawals: Sequence[Payload] = (),
    replaced: tuple[Payload, Sequence[Payload]] | None = None,
    successor: Payload | None = None,
    assessment: Payload | None = None,
    delta: Payload | None = None,
    membership: Membership | None = None,
) -> Payload:
    """The payload of an ``experiment.card``.

    ``replaced`` is the registration that this one supersedes, with its runs. ``successor`` is one
    that supersedes this. ``assessment`` comes from #28 and ``delta`` from #31.
    """
    overlap = assess(item, membership, at=at) if isinstance(item, dict) and "membership" in item else None
    return _analyse(
        item, runs, at=at, withdrawals=withdrawals, replaced=replaced, successor=successor,
        assessment=assessment, delta=delta, overlap=overlap,
    )


def _analyse(
    item: Payload, runs: Sequence[Payload], *, at: str, withdrawals: Sequence[Payload] = (),
    replaced: tuple[Payload, Sequence[Payload]] | None = None, successor: Payload | None = None,
    assessment: Payload | None = None, delta: Payload | None = None, overlap: Record | None = None,
) -> Payload:
    broken = set(design_problems(item))
    this, notes = payload_digest(item), set()
    membership_status = overlap["payload"]["status"] if overlap is not None else "LEGACY"
    if overlap is not None:
        if membership_status in ("OVERLAP", "DUPLICATE"):
            broken.update(overlap["payload"]["reasons"])
        elif membership_status == "UNKNOWN":
            notes.update(overlap["payload"]["reasons"])
            notes.add("membership_unassessed")
    scopes = _scopes(item)
    arms = {arm["role"]: arm["id"] for arm in item["arms"]}
    seeds, limit = item["analysis"]["seeds"], item["analysis"]["maximum_attempts"]
    withdrawn: dict[tuple[str, str], str] = {}
    for entry in withdrawals:
        validate(entry, "experiment/withdrawal-1.0.0.json")
        if parse_time(entry["at"]) <= parse_time(at):
            withdrawn[entry["kind"], entry["subject"]] = entry["reason"]

    ledger: list[Payload] = []

    def record(event: str, reason: str, run: Payload | None = None, arm: str | None = None, seed: int | None = None) -> None:
        ledger.append({
            "run": payload_digest(run) if run else None, "arm": run["arm"] if run else arm,
            "seed": run["seed"] if run else seed, "event": event, "reason": reason,
        })

    usable: dict[tuple[str, int], Payload] = {}
    attempts: dict[tuple[str, int], set[int]] = defaultdict(set)
    excluded: set[int] = set()
    # The first full result of each planned run, also if it was withdrawn or excluded later.
    original: dict[tuple[str, int], Payload] = {}
    for run in runs:
        _check_run(run, item)
    for run in sorted(runs, key=lambda r: (r["arm"], r["seed"], r["attempt"])):
        key = (run["arm"], run["seed"])
        if run["attempt"] in attempts[key]:
            raise ContractError("duplicate_attempt")
        attempts[key].add(run["attempt"])
        reasons = _reasons(run, item, this, scopes, at) if run["status"] == "completed" else set()
        if run["status"] == "completed" and not reasons:
            original.setdefault(key, run)
        if ("run", payload_digest(run)) in withdrawn:
            record("withdrawn", withdrawn["run", payload_digest(run)], run)
            notes.add("run_withdrawn")
        elif run["status"] != "completed":
            record(run["status"], run["failure"], run)
            if run["status"] == "aborted":
                notes.add("run_aborted_by_operator")
        elif reasons:
            for reason in sorted(reasons):
                record("not_usable", reason, run)
            notes |= reasons
        elif run["exclusion"] is not None:
            if run["exclusion"] in item["analysis"]["exclusions"]:
                excluded.add(run["seed"])
                record("excluded", run["exclusion"], run)
            else:
                notes.add("exclusion_not_registered")
                record("not_usable", "exclusion_not_registered", run)
        elif key in usable:
            notes.add("repeated_after_success")
            record("not_usable", "repeated_after_success", run)
        else:
            usable[key] = run
    for (arm, seed), numbers in sorted(attempts.items()):
        if numbers != set(range(1, max(numbers) + 1)):
            notes.add("attempt_omitted")
            record("absent", "attempt_omitted", arm=arm, seed=seed)

    pairs = []
    for seed in sorted(seeds):
        sides = [usable.get((arms[role], seed)) for role in ("baseline", "treatment")]
        for role, side in zip(("baseline", "treatment"), sides, strict=True):
            if side is None and not attempts.get((arms[role], seed)):
                record("absent", "planned_run_missing", arm=arms[role], seed=seed)
        if seed in excluded:
            continue
        if sides[0] and sides[1]:
            if "training_population" not in item["factor"] and (
                set(sides[0]["trained_cells"]) != set(sides[1]["trained_cells"])
            ):
                notes.add("arms_trained_on_different_populations")
                record("not_usable", "arms_trained_on_different_populations", arm=arms["treatment"], seed=seed)
                continue
            pairs.append((sides[0], sides[1]))
    gone = len(seeds) - len(pairs) - len(excluded & set(seeds))
    if gone:
        notes.add("pairs_missing")

    exploratory = False
    if item["supersedes"] is not None:
        if replaced is None:
            notes.add("replaced_registration_not_supplied")
            exploratory = True
        elif amendments(replaced[0], item) and replaced[1]:
            # Somebody had results before deciding this.
            notes |= {f"{part}_changed_after_results" for part in amendments(replaced[0], item)}
            exploratory = True
    status = "analysed"
    if broken:
        status = "invalid"
    if successor is not None:
        amendments(item, successor)
        status = "superseded"
    if ("registration", this) in withdrawn:
        status = "withdrawn"

    analysis = item["analysis"]
    error = Fraction(analysis["error"]["num"], analysis["error"]["den"])
    limits = {entry["id"]: entry["largest_loss"] for entry in item["subgroups"]}
    margin = item["hypothesis"]["margin"] * (1 if item["hypothesis"]["kind"] == "better" else -1)

    def differences(chosen: list[tuple[Payload, Payload]], endpoint: Payload, scope: Scope) -> list[int]:
        def value(run: Payload) -> int:
            return int(next(
                e["value"] for e in run["results"]
                if (e["endpoint"], e["scope"]["kind"], e["scope"]["id"] or "") == (endpoint["id"], *scope)
            ))

        sign = 1 if endpoint["higher_is_better"] else -1
        return [sign * (value(two) - value(one)) for one, two in chosen]

    def judge(numbers: list[int], endpoint: Payload, scope: Scope) -> tuple[str, Any]:
        """The finding and the interval behind it."""
        if len(numbers) < analysis["minimum_pairs"]:
            return "not_estimable", (None, None, None)
        bounds = interval(numbers, resamples=analysis["resamples"], seed=analysis["resampling_seed"], error=error)
        _, low, high = bounds
        if endpoint["primary"] and scope == ALL:
            return ("supported" if low > margin else "worse" if high < min(margin, 0) else "not_shown"), bounds
        limit = -limits.get(scope[1], 0)
        if endpoint["primary"] and scope[0] == "subgroup" and low < limit:
            # Harm need not be proved. It has to be ruled out.
            return ("worse" if high < limit else "not_shown"), bounds
        return "described", bounds  # Reported, and no conclusion is drawn.

    # The same pairs with every first result put back, whoever removed it and why.
    restored = [
        (original[arms["baseline"], seed], original[arms["treatment"], seed])
        for seed in sorted(seeds)
        if (arms["baseline"], seed) in original and (arms["treatment"], seed) in original
    ]
    estimates, main = [], {"finding": "not_estimable"}
    for endpoint in item["endpoints"]:
        for scope, records in sorted(scopes.items()):
            finding, (middle, low, high) = judge(differences(pairs, endpoint, scope), endpoint, scope)
            if endpoint["primary"] and pairs != restored:
                before, _ = judge(differences(restored, endpoint, scope), endpoint, scope)
                if before != finding:
                    notes.add("depends_on_removed_runs")
                if scope[0] == "subgroup" and before == "worse":
                    notes.add("subgroup_loss_before_removal")
            if endpoint["primary"] and scope[0] == "subgroup" and finding in ("worse", "not_shown"):
                notes.add("subgroup_loss_shown" if finding == "worse" else "subgroup_loss_not_ruled_out")
            estimates.append({
                "endpoint": endpoint["id"], "primary": endpoint["primary"],
                "scope": {"kind": scope[0], "id": scope[1] or None},
                "planned_pairs": len(seeds), "complete_pairs": len(pairs), "records": records,
                "difference": _ratio(middle), "low": _ratio(low), "high": _ratio(high), "finding": finding,
            })
            if endpoint["primary"] and scope == ALL:
                main = estimates[-1]
    # Gaps and removals can hide a loss as well as make a gain. A loss that still shows is kept.
    if main["finding"] in ("supported", "not_shown") and (gone or notes & SELECTIVE):
        main["finding"] = "incomplete"
    if main["finding"] == "supported" and membership_status not in ("LEGACY", "DISJOINT"):
        main["finding"] = "incomplete"

    privacy = "no_claim"
    if item["privacy"]["claim"] != "none":
        privacy = "unsupported"
        if assessment is not None:
            validate(assessment, "observer/assessment-1.0.0.json")
            if (
                payload_digest(assessment) == item["privacy"]["assessment"]
                and assessment["claim"] == item["privacy"]["claim"]
                and assessment["status"] == "consistent"
            ):
                privacy = "consistent_on_paper"
        if privacy == "unsupported":
            notes.add("privacy_claim_unsupported")

    reproduction = "not_planned" if item["reproduction"] is None else "not_done"
    if delta is not None and item["reproduction"] is not None:
        validate(delta, "environment/delta-1.0.0.json")
        if delta["protocol"] != item["reproduction"]:
            raise ContractError("reproduction_mismatch")
        state = {entry["question"]: entry["status"] for entry in delta["findings"]}["second_operator"]
        reproduction = {
            "agrees": "second_operator_agrees", "disagrees": "second_operator_disagrees",
            "no_evidence": "not_done",
        }.get(state, "incomplete")

    chosen = [arms["baseline"], arms["treatment"]]
    fields = {} if overlap is None else {"membership": {
        "status": membership_status, "evidence": overlap["envelope"]["digest"], "basis": payload_digest(overlap["payload"]),
    }}
    return {
        "schema_version": "1.1.0" if overlap is not None else "1.0.0", "synthetic": True, "registration": this,
        "runs": sorted(payload_digest(run) for run in runs),
        "status": status, "standing": "exploratory" if exploratory else "confirmatory",
        # The estimates stay visible. Only a sound, current registration gets a finding.
        "finding": main["finding"] if status == "analysed" else "none",
        "estimates": estimates,
        "pairs": {"planned": len(seeds), "complete": len(pairs), "missing": gone, "excluded": len(excluded & set(seeds))},
        "clients": [
            {"arm": arm, **{s: sum(run["clients"][s] for run in runs if run["arm"] == arm) for s in STAGES}}
            for arm in chosen
        ],
        "cost": [
            {
                "arm": arm, "runs": sum(run["arm"] == arm for run in runs),
                **{name: sum(run["cost"][name] for run in runs if run["arm"] == arm) for name in ("seconds", "bytes")},
            }
            for arm in chosen
        ],
        "ledger": ledger, "privacy": privacy, "reproduction": reproduction,
        "learning_validity_review": "NOT_OBTAINED",
        "problems": sorted(broken | notes), "limitations": item["limitations"],
        **fields,
    }


def seal_card(
    registration: Record, runs: Sequence[Record], *, actor: dict[str, str], created_at: str,
    membership: Membership | None = None, **options: Any,
) -> Record:
    """Always NO_DECISION. A null, adverse or invalid result is sealed like any other."""
    if verify(registration)["envelope"]["kind"] != "experiment.registration" or any(
        verify(run)["envelope"]["kind"] != "experiment.run" for run in runs
    ):
        raise ContractError("wrong_kind")
    item, epoch = registration["payload"], registration["envelope"]["policy_epoch"]
    overlap = assess(item, membership, at=created_at, policy_epoch=epoch) if "membership" in item else None
    payload = _analyse(item, [run["payload"] for run in runs], at=created_at, overlap=overlap, **options)
    return seal(
        kind="experiment.card",
        subject_id=f"{registration['envelope']['subject']['id']}#card",
        payload=payload,
        purpose="evaluation",
        actor=actor,
        policy_epoch=epoch,
        created_at=created_at,
        inputs=[reference("registration", registration), *(reference("run", run) for run in runs),
                *([reference("membership", overlap)] if overlap is not None else [])],
        outcome="NO_DECISION",
        reasons=sorted({f"finding_{payload['finding']}", f"status_{payload['status']}", payload["standing"], "review_not_obtained", *payload["problems"]}),
        invalidated_by=["input_changed", "registration_superseded", "run_withdrawn"],
    )
