"""Decide whether a privacy case contradicts itself. Nothing here can accept one."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, Record, payload_digest, reference, seal, validate, verify

from . import accounting, views
from .views import Case, Finding

CASE = "observer/case-1.0.0.json"
# Not contradictions: this module does not know enough to judge them.
_INCOMPLETE = frozenset({"missing_observer_class", "theorem_not_modelled", "unclassified_view"})
_INPUTS = {
    "adjacency": ("inconsistent_adjacency",),
    "unit": ("contributions_not_bounded",),
    "sampling": ("inconsistent_sampling", "amplification_unsupported"),
    "clipping": ("clipping_not_enforced",),
    "sensitivity": ("sensitivity_not_derived", "sensitivity_understated"),
    "noise": ("noise_undercalibrated", "noise_support_truncated", "noise_parameters", "noise_adder_claimed", "noise_adder_view_understated"),
    "finite_arithmetic": ("finite_arithmetic_unsupported",),
    "entropy": ("entropy_not_secret", "no_honest_noise", "noise_redrawn", "entropy_reused"),
    "epsilon_delta": ("claim_without_parameters", "claim_below_spend", "epsilon_below_mechanism", "invalid_delta"),
    "composition": ("budget_exceeded", "undercharged", "unaccounted_release", "charged_after_release", "release_class_mismatch"),
    "retry": ("unaccounted_retry", "retry_order_invalid"),
    "abort": ("aborted_charge_refunded", "data_dependent_abort"),
}


def _basis(case: Case) -> list[Finding]:
    """What was offered as the reason to believe the claim, and why it is not enough."""
    claim = case["claim"]
    basis, kind = set(claim["basis"]), claim["kind"]
    found: list[Finding] = []
    if kind == "none":
        return found
    if not claim["observers"]:
        found.append(("claim_without_observers", "claim"))
    if kind == "differential_privacy":
        if "dp_mechanism" not in basis or not claim["mechanism"] or not claim["accountant"]:
            found.append(("mechanism_or_accountant_missing", "claim"))
            if "secure_aggregation" in basis:
                found.append(("aggregation_is_not_differential_privacy", "claim"))
    elif not basis & {"secure_aggregation", "hiding_assumption"}:
        found.append(("confidentiality_without_argument", "claim"))
    if basis and basis <= {"canary_scan"}:
        found.append(("canary_scan_establishes_nothing", "claim"))
    return found


def findings(case: Case) -> list[Finding]:
    version = case.get("schema_version") if isinstance(case, dict) else None
    validate(case, "observer/case-1.1.0.json" if version == "1.1.0" else CASE)
    broken = sorted(set(views.structure(case)))
    if broken:
        return broken
    claim, exposed = case["claim"], views.exposed(case)
    found = [*views.coverage(case), *views.consistency(case), *_basis(case), *accounting.releases(case)]
    if claim["kind"] != "none":
        for observer in claim["observers"]:
            found += [("unprotected_view", f"{observer}/{item}") for item in exposed[observer]]
    if claim["kind"] == "differential_privacy":
        found += accounting.retries(case)
        if claim["mechanism"] and claim["accountant"]:
            found += accounting.mechanism(case)
    return sorted(set(found))


def _conditions(case: Case) -> list[str]:
    """What a consistent case still takes on trust."""
    claim = case["claim"]
    if claim["kind"] == "none":
        return []
    result = {"declared_views_are_complete", "independent_privacy_review"}
    if "secure_aggregation" in claim["basis"]:
        result.add("aggregation_threshold_holds")
    if any(v["treatment"] == "computationally_hidden" for v in case["views"]):
        result.add("hiding_assumptions_hold")
    mechanism = claim["mechanism"]
    if mechanism:
        result |= {"sensitivity_derivation_is_correct", "sampler_has_the_stated_law"}
        result.add("timing_does_not_reveal_noise")
        if mechanism["clipping"]["enforced_by"] == "proved_range":
            result.add("range_proof_is_sound")
    return sorted(result)


def assess(case: Case) -> dict[str, Any]:
    """The payload of an ``observer.assessment``."""
    found = findings(case)
    codes = {code for code, _ in found}
    sound = not codes & {code for code, _ in views.structure(case)}
    exposed = views.exposed(case) if sound else {}
    claim = case["claim"]
    coalitions = [item for item in case["observers"] if item["members"]]
    inputs = []
    if claim["kind"] == "differential_privacy":
        ready = bool(claim["mechanism"] and claim["accountant"])
        for name, against in sorted(_INPUTS.items()):
            state = "contradicted" if codes & set(against) else "stated" if ready else "missing"
            inputs.append({"input": name, "state": state})
    epsilon, delta = accounting.spent(case)
    spent = [
        {"observer": key, "epsilon": accounting.ratio(epsilon), "delta": accounting.ratio(delta)}
        for key in sorted(claim["observers"])
        if claim["kind"] == "differential_privacy"
    ]
    return {
        "schema_version": "1.0.0",
        "case": payload_digest(case),
        "claim": claim["kind"],
        "status": "consistent" if not codes else "incomplete" if codes <= _INCOMPLETE else "refused",
        "findings": [{"code": code, "subject": subject} for code, subject in found],
        "matrix": [
            {
                "observer": item["id"],
                "role": item["role"],
                "claimed": item["id"] in claim["observers"],
                "exposed": exposed.get(item["id"], []),
                "unprotected_with": sorted(
                    group["id"]
                    for group in coalitions
                    if item["id"] != group["id"]
                    and item["id"] in views.everyone_in(case, group["id"])
                    and exposed.get(group["id"])
                ),
            }
            for item in sorted(case["observers"], key=lambda item: str(item["id"]))
        ],
        "inputs": inputs,
        "spent": spent,
        "conditions": _conditions(case),
    }


def seal_assessment(case: Record, *, actor: dict[str, str], created_at: str) -> Record:
    """FAIL if the case was refused, otherwise NO_DECISION. There is no PASS."""
    if verify(case)["envelope"]["kind"] != "observer.case":
        raise ContractError("wrong_kind")
    payload = assess(case["payload"])
    codes = sorted({item["code"] for item in payload["findings"]})
    return seal(
        kind="observer.assessment",
        subject_id=f"{case['envelope']['subject']['id']}#assessment",
        payload=payload,
        purpose="evaluation",
        actor=actor,
        policy_epoch=case["envelope"]["policy_epoch"],
        created_at=created_at,
        inputs=[reference("case", case)],
        outcome="FAIL" if payload["status"] == "refused" else "NO_DECISION",
        reasons=[f"case_{payload['status']}", *codes][:64],
        invalidated_by=[
            "audience_changed", "input_changed", "mechanism_changed", "new_observer", "new_release",
        ],
    )
