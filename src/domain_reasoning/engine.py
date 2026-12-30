"""Check a proposal, ask the checkers of its family, and say which claim is left standing.

A proposal can come from a model. It chooses a family, a claim and stored evidence. It cannot bring
evidence, choose a checker, set what the host sets, or raise what comes out.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import (
    ContractError,
    Record,
    canonical,
    parse_time,
    reference,
    seal,
    sha256,
    verify,
)

from .checkers import Checked, Inputs, code_of, compute
from .recipes import RECIPES, Recipe

KIND = "domain_reasoning.proposal"
_ACTOR = {"id": "tool:domain-reasoning", "role": "producer"}
_WRITERS = frozenset({"agent", "model", "proposer", "specialist"})


@dataclass(frozen=True)
class Desk:
    """What the host provides: stored records by digest, the time, and settings per family.

    Settings carry what a proposal must never supply, such as today's proof digest, the authors of a
    change, or the measured boards.
    """

    records: Mapping[str, Record]
    now: str
    settings: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    is_revoked: Callable[[str], bool] = lambda _: False


def _refusals(proposal: Record, desk: Desk) -> tuple[set[str], dict[str, list[Record]]]:
    if verify(proposal)["envelope"]["kind"] != KIND:
        raise ContractError("wrong_kind")
    now = parse_time(desk.now)
    body = proposal["payload"]
    recipe, found = RECIPES[body["family"]], set()
    if body["claim"] not in recipe.claims and body["claim"] not in recipe.never:
        found.add("unknown_claim")
    if recipe.target != (body["target"] is not None):
        found.add("target_required" if recipe.target else "unexpected_target")
    evidence: dict[str, list[Record]] = defaultdict(list)
    size = 0
    for item in body["evidence"]:
        if item["role"] not in recipe.roles:
            found.add("unknown_evidence_role")
            continue
        record = desk.records.get(item["digest"])
        if record is None:
            found.add("evidence_not_stored")
            continue
        try:
            verify(record)
        except ContractError:
            found.add("evidence_invalid")
            continue
        envelope = record["envelope"]
        if envelope["digest"] != item["digest"]:
            found.add("evidence_invalid")
        if envelope["kind"] != recipe.roles[item["role"]][0]:
            found.add("wrong_evidence_kind")
            continue
        if parse_time(envelope["created_at"]) > now:
            found.add("evidence_from_future")
        if any(desk.is_revoked(key) for key in
               (envelope["digest"], envelope["subject"]["id"], envelope["actor"]["id"])):
            found.add("evidence_withdrawn")
        if envelope["actor"]["id"] == proposal["envelope"]["actor"]["id"] or envelope["actor"]["role"] in _WRITERS:
            # A generated record is not evidence, even when it has the right shape.
            found.add("evidence_from_proposer")
        size += len(canonical(record))
        evidence[item["role"]].append(record)
    if size > body["limits"]["evidence_bytes"]:
        found.add("evidence_too_large")
    if body["computation"] is not None:
        if body["computation"]["operation"] not in recipe.computes:
            found.add("computation_not_allowed")
        if body["evidence"] or body["claim"] != "computed_value":
            found.add("computation_needs_its_own_proposal")
    elif body["claim"] == "computed_value":
        found.add("computation_missing")
    else:
        for role, (_, fewest, most) in recipe.roles.items():
            count = sum(item["role"] == role for item in body["evidence"])
            if count < fewest:
                found.add("evidence_missing")
            if count > most:
                found.add("too_much_evidence")
        if set(recipe.settings) - set(desk.settings.get(body["family"], {})):
            found.add("host_setting_missing")
    return found, dict(evidence)


def preflight(proposal: Record, desk: Desk) -> list[str]:
    """Why this proposal must not reach a checker. Runs none. Empty means it may, not that it is right."""
    return sorted(_refusals(proposal, desk)[0])


def _gather(recipe: Recipe, body: dict[str, Any], evidence: dict[str, list[Record]], desk: Desk) -> list[Checked]:
    inputs = Inputs(evidence, dict(desk.settings.get(body["family"], {})), body["target"],
                    _ACTOR, desk.now, is_revoked=desk.is_revoked, claim=body["claim"])
    subject, revision = recipe.subject(inputs)
    if revision is None:
        raise ContractError("revision_not_stated")
    if (subject, revision) != (body["subject"]["id"], body["subject"]["revision"]):
        raise ContractError("subject_mismatch")
    return recipe.run(inputs)


def _calculate(body: dict[str, Any]) -> tuple[Checked, dict[str, Any]]:
    asked = body["computation"]
    state, value, name = compute(asked["operation"], asked["given"])
    right = state == "value" and value == asked["expected"]
    said = Checked(name, code_of(name), "NOT_APPLICABLE", ["value_agrees" if right else "value_differs"])
    if right:
        said.holds.add("computed_value")
    elif state == "value":
        said.refutes.add("computed_value")
    else:
        said.reasons = ["input_rejected"]
        said.missing.add("input_rejected")
    return said, {**asked, "state": state, "value": value}


def reason(proposal: Record, desk: Desk) -> Record:
    """A sealed finding. FAIL if the claim is refuted, otherwise NO_DECISION. There is no PASS."""
    refused, evidence = _refusals(proposal, desk)
    if refused:
        raise ContractError("proposal_refused", ",".join(sorted(refused)))
    body = proposal["payload"]
    recipe, asked = RECIPES[body["family"]], body["claim"]
    calculation, missing = None, set()
    said: list[Checked] = []
    try:
        if body["computation"] is not None:
            one, calculation = _calculate(body)
            said = [one]
        else:
            said = _gather(recipe, body, evidence, desk)
    except ContractError as error:
        # The evidence does not fit the question. That answers nothing, for or against.
        missing.add(error.code)

    holds = set().union(*(item.holds for item in said))
    refutes = set().union(*(item.refutes for item in said))
    missing |= set().union(*(item.missing for item in said))
    contradictions = set().union(*(item.contradictions for item in said))
    disputed = (holds & refutes).union(*(item.disputed for item in said))
    if holds & refutes:
        contradictions.add("checkers_disagree")
    # A claim with several answers stands only if every one of them that speaks to it agrees.
    silent = {
        claim for claim in holds
        if any(claim not in item.holds and item.missing for item in said if item.name in
               {other.name for other in said if claim in other.holds})
    }
    kept = [claim for claim in recipe.claims if claim in holds - refutes - silent - disputed]

    if asked in recipe.never:
        standing = "refuted" if asked in refutes else "never_supported"
        missing.add(recipe.never[asked])
    elif asked in disputed:
        standing = "contradicted"
    elif asked in refutes:
        standing = "refuted"
    elif asked in kept:
        standing = "supported_in_scope"
    else:
        standing = "undecided"
    strongest = kept[0] if kept else None
    draft = "kept" if standing == "supported_in_scope" else "corrected" if strongest else "withheld"

    text = body["explanation"]
    assumptions = {(code, "checker") for item in said for code in item.assumptions}
    assumptions |= {(code, "proposer") for code in body["assumptions"]}
    payload = {
        "schema_version": "1.0.0", "proposal": proposal["envelope"]["digest"], "family": body["family"],
        "recipe": body["recipe"], "subject": body["subject"],
        "claim": {"asked": asked, "standing": standing, "draft": draft, "strongest": strongest},
        "checkers": [
            {"name": item.name, "code": item.code, "outcome": item.outcome, "reasons": sorted(set(item.reasons)),
             "record": item.record["envelope"]["digest"] if item.record else None}
            for item in said
        ],
        "computation": calculation,
        "evidence": [
            {"role": role, "kind": record["envelope"]["kind"], "id": record["envelope"]["subject"]["id"],
             "digest": record["envelope"]["digest"]}
            for role in sorted(evidence) for record in evidence[role]
        ],
        "assumptions": [{"code": code, "source": source} for code, source in sorted(assumptions)],
        "explanation": text and {
            "digest": sha256(text.encode()), "origin": "generated", "counts_as_evidence": False},
        "contradictions": sorted(contradictions), "missing": sorted(missing),
        "not_shown": sorted(set().union(*(item.not_shown for item in said))),
        "limitations": list(recipe.limitations), "independent_review": "NOT_OBTAINED",
    }
    cited = {record["envelope"]["digest"]: record for rows in evidence.values() for record in rows}
    return seal(
        kind="domain_reasoning.finding", subject_id=f"finding:{proposal['envelope']['digest'][7:39]}",
        payload=payload, purpose="evidence", actor=_ACTOR, policy_epoch=proposal["envelope"]["policy_epoch"],
        created_at=desk.now,
        inputs=[
            reference("proposal", proposal), *(reference("evidence", record) for record in cited.values()),
            *(reference("checker_result", item.record) for item in said if item.record),
        ],
        outcome="FAIL" if standing == "refuted" else "NO_DECISION",
        reasons=[f"claim_{standing}", f"draft_{draft}"],
        invalidated_by=["checker_changed", "evidence_changed", "recipe_changed", "subject_changed"],
    )


def explain(finding: Record) -> list[str]:
    """Plain lines for a person or a prompt, built from codes only. Generated text never appears here."""
    body = verify(finding)["payload"]
    if finding["envelope"]["kind"] != "domain_reasoning.finding":
        raise ContractError("wrong_kind")
    claim, subject = body["claim"], body["subject"]
    lines = [f"{claim['asked']}: {claim['standing']} for {subject['id']} at {subject['revision']}"]
    if claim["draft"] == "corrected":
        lines.append(f"what the evidence does support: {claim['strongest']}")
    for row in body["checkers"]:
        lines.append(f"checker {row['name']}: {row['outcome']} ({', '.join(row['reasons'])})")
    for name in ("contradictions", "missing", "not_shown"):
        if body[name]:
            lines.append(f"{name.replace('_', ' ')}: {', '.join(body[name])}")
    if body["assumptions"]:
        lines.append("assumed: " + ", ".join(row["code"] for row in body["assumptions"]))
    return [*lines, "independent review: not obtained"]
