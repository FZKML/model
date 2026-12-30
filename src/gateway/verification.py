"""Verify structured statements while the gateway holds the rights to their cited inputs."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any

from domain_reasoning import Desk, reason
from domain_reasoning.checkers import code_of
from engineering_query import Workspace, declared_value
from fzkml_common import ContractError, Record, canonical, sha256, verify

from .statements import CONFLICTS, STALE, Passage, Quote, Statement, locate


@dataclass(frozen=True)
class RecipeBinding:
    """Host-provided reasoning inputs. The provider can reference a proposal, never create a binding.

    Every proposal input is tied to the exact quote from which the host imported it. Bindings
    are scoped to a session and must be curated for that session's evidence permissions.
    """

    repository: str
    revision: str
    proposal: Record = field(repr=False)
    desk: Desk = field(repr=False)
    citations: Mapping[str, str] = field(repr=False)
    """Evidence record digest to quote pin."""
    assumptions: tuple[str, ...] = ()
    """Proposed checker assumptions to advertise. Verification still compares the actual result."""


def quote_pin(quote: Quote) -> str:
    """Bind the quote to its full repository, tree, blob, location and source identity."""
    return sha256(canonical([dict(quote.passage.citation), quote.digest()]))


def recipe_offers(bindings: Mapping[str, RecipeBinding], passages: Sequence[Passage]) -> list[dict[str, Any]]:
    """Advertise only bindings whose complete quote inputs fit the authorized prompt."""
    visible = {quote_pin(locate(passage, passage.text)): passage for passage in passages
               if not (CONFLICTS | STALE).intersection(passage.states)}
    offers = []
    for key, binding in sorted(bindings.items()):
        pins = set(binding.citations.values())
        if not pins or not pins <= visible.keys():
            continue
        try:
            proposal = verify(binding.proposal)
        except ContractError:
            continue
        envelope, body = proposal["envelope"], proposal["payload"]
        if envelope["kind"] != "domain_reasoning.proposal" or envelope["digest"] != key:
            continue
        if ({item["digest"] for item in body["evidence"]} != binding.citations.keys()
                or body["computation"] is not None or body["assumptions"]):
            continue
        subject = body["subject"]
        if not any((visible[pin].citation["repository"], visible[pin].citation["commit"]) ==
                   (binding.repository, binding.revision) for pin in pins):
            continue
        offers.append({
            "claim": {"subject": {"repository": binding.repository, "revision": binding.revision,
                                  "id": subject["id"], "evidence_revision": subject["revision"]},
                      "predicate": body["claim"],
                      "basis": key, "assumptions": sorted(set(binding.assumptions)), "value": None, "unit": None},
            "passages": sorted(visible[pin].id for pin in pins),
        })
        if len(offers) == 32:
            break
    return offers


@cache
def _code() -> str:
    return sha256(Path(__file__).read_bytes())


@dataclass(frozen=True)
class _Result:
    status: str
    reason: str
    finding: Record | None = None


def _unsupported() -> _Result:
    return _Result("insufficient_evidence", "statement_insufficient")


def _contradicted() -> _Result:
    return _Result("contradicted", "statement_contradicted")


def _fact(item: dict[str, Any], predicate: str, workspace: Workspace,
          pins: Mapping[str, str]) -> tuple[Any, str | None]:
    role, status = item["role"], item["status"]
    if predicate == "indexed_definition" and role == "definition":
        return True, None
    if predicate == "build_activation" and role == "definition" and status in ("active", "inactive"):
        return status, None
    if predicate == "dependency_alignment" and role == "dependency" and item["kind"] == "package":
        if status in ("pinned_here", "pinned_elsewhere", "not_pinned") and item["about"] in pins:
            return {"repository": item["about"], "revision": pins[item["about"]], "alignment": status}, None
    if predicate in ("declared_parameter", "declared_interval") and role == "rule":
        # A declaration can be read even when the implementation trace has missing slots.
        # A stale rule or a rule with inaccessible or conflicting evidence cannot be used.
        missing_slots = {"constraint_not_found", "implementation_not_found", "reference_not_found", "test_not_found"}
        if status != "linked" and (status != "unknown" or not set(item["notes"]) <= missing_slots):
            raise ContractError("rule_not_established")
        cited = item["citation"]
        revision = workspace.get(cited["repository"], cited["commit"])
        if revision is None:
            raise ContractError("rule_not_established")
        # Only the already-held file is read. A rule whose contract is elsewhere is unavailable here.
        view = workspace.view(revision, frozenset({cited["path"]}))
        value = declared_value(view, cited)
        if (predicate, value["type"]) == ("declared_parameter", "parameter"):
            return value["value"], None
        if (predicate, value["type"]) == ("declared_interval", "interval"):
            return {key: value[key] for key in ("low", "high", "stage")}, value["unit"]
    raise ContractError("fact_not_established")


_FACT_ROLES = {
    "indexed_definition": "definition",
    "build_activation": "definition",
    "dependency_alignment": "dependency",
    "declared_parameter": "rule",
    "declared_interval": "rule",
}


def _factual(statement: Statement, claim: Mapping[str, Any], evidence: Record, workspace: Workspace,
             pins: Mapping[str, str]) -> _Result:
    subject, predicate = claim["subject"], claim["predicate"]
    role = _FACT_ROLES.get(predicate)
    if subject["evidence_revision"] is not None or role is None:
        return _unsupported()
    whole = {(quote.passage.source, canonical(dict(quote.passage.citation))) for quote in statement.quotes
             if quote.text == quote.passage.text}
    facts = set()
    for item in evidence["payload"]["items"]:
        cited = item["citation"]
        if (item["role"] != role or item["subject"] != subject["id"]
                or (cited["repository"], cited["commit"]) != (subject["repository"], subject["revision"])):
            continue
        if predicate == "dependency_alignment" and item["kind"] != "package":
            continue
        if predicate.startswith("declared_") and item["kind"] != predicate.removeprefix("declared_"):
            continue
        # The query has already authorized this metadata. It can veto a claim even
        # when the provider omits its citation. Reading a value still requires a whole quote.
        states = {item["status"], *item.get("notes", ())}
        if states & CONFLICTS:
            return _contradicted()
        if states & STALE or (item["source"], canonical(cited)) not in whole:
            continue
        try:
            value, unit = _fact(item, predicate, workspace, pins)
            facts.add(canonical([value, unit]))
        except ContractError:
            continue
    if len(facts) > 1:
        return _contradicted()
    if not facts or claim["assumptions"]:
        return _unsupported()
    expected = canonical([claim["value"], claim["unit"]])
    return _Result("verified_fact", "fact_matches") if expected in facts else _contradicted()


def _recipe(statement: Statement, claim: Mapping[str, Any], binding: RecipeBinding,
            now: str, revoked: Callable[[str], bool]) -> _Result:
    proposal = verify(binding.proposal)
    envelope, body = proposal["envelope"], proposal["payload"]
    if envelope["kind"] != "domain_reasoning.proposal" or envelope["digest"] != claim["basis"]:
        return _unsupported()
    subject = claim["subject"]
    if (subject["repository"], subject["revision"], subject["id"], subject["evidence_revision"],
            claim["predicate"]) != (
        binding.repository, binding.revision, body["subject"]["id"], body["subject"]["revision"], body["claim"],
    ):
        return _unsupported()
    if (claim["value"] is not None or claim["unit"] is not None or body["computation"] is not None
            or body["assumptions"]):
        return _unsupported()
    # A model cannot substitute a different quote for one of the checked source inputs.
    if any(quote.text != quote.passage.text for quote in statement.quotes):
        return _unsupported()
    pins = {quote_pin(quote) for quote in statement.quotes}
    inputs = {item["digest"] for item in body["evidence"]}
    if not inputs or inputs != binding.citations.keys() or pins != set(binding.citations.values()):
        return _unsupported()
    if not any((quote.passage.citation["repository"], quote.passage.citation["commit"]) ==
               (subject["repository"], subject["revision"]) for quote in statement.quotes):
        return _unsupported()
    if any(revoked(key) for key in (envelope["digest"], envelope["subject"]["id"], envelope["actor"]["id"])):
        return _unsupported()
    desk = replace(binding.desk, now=now, is_revoked=lambda key: revoked(key) or binding.desk.is_revoked(key))
    finding = reason(proposal, desk)
    result = finding["payload"]
    standing = result["claim"]["standing"]
    if standing in ("refuted", "contradicted") or result["contradictions"]:
        return replace(_contradicted(), finding=finding)
    assumptions = {row["code"] for row in result["assumptions"] if row["source"] == "checker"}
    if standing != "supported_in_scope" or assumptions != set(claim["assumptions"]):
        return replace(_unsupported(), finding=finding)
    return _Result("deterministic_conclusion", "recipe_supports_claim", finding)


def check_statement(
    statement: Statement, evidence: Record, workspace: Workspace, bindings: Mapping[str, RecipeBinding],
    now: str, revoked: Callable[[str], bool], *, pins: Mapping[str, str] | None = None,
) -> tuple[Statement, dict[str, Any]]:
    """Return canonical prose and a redacted trace. Never display provider prose as a verified claim."""
    claim = statement.claim
    assert claim is not None
    outcome = _unsupported()
    states = {state for quote in statement.quotes for state in quote.passage.states}
    try:
        if states & CONFLICTS:
            outcome = _contradicted()
        elif not states & STALE:
            if claim["basis"] is None:
                outcome = _factual(statement, claim, evidence, workspace, pins or {})
            elif binding := bindings.get(claim["basis"]):
                outcome = _recipe(statement, claim, binding, now, revoked)
    except ContractError:
        # The answer must not reveal unavailable records or the checker's input details.
        pass
    finding = outcome.finding
    checkers = []
    if finding:
        checkers = [[row["name"], row["code"]] for row in finding["payload"]["checkers"]]
        checkers.append(["domain_reasoning", code_of("domain_reasoning")])
    inputs = sorted(quote_pin(quote) for quote in statement.quotes)
    if finding:
        inputs.append(sha256(canonical(dict(bindings[claim["basis"]].citations))))
    trace = {
        "claim": sha256(canonical(claim)), "scope": sha256(canonical(claim["subject"])),
        "evidence": sha256(canonical([evidence["envelope"]["subject"]["digest"], inputs])),
        "checker": sha256(canonical([_code(), sorted(checkers)])),
        "finding": finding["envelope"]["digest"] if finding else None,
        "status": outcome.status, "reason": outcome.reason,
    }
    if outcome.status in ("verified_fact", "deterministic_conclusion"):
        subject = claim["subject"]
        text = f"{subject['repository']}@{subject['revision']} {subject['id']}: {claim['predicate']}"
        if subject["evidence_revision"] is not None:
            text += f" (evidence revision {subject['evidence_revision']})"
        if claim["value"] is not None:
            text += f" = {canonical(claim['value']).decode()}"
        if claim["unit"] is not None:
            text += f" [{claim['unit']}]"
        if claim["assumptions"]:
            text += f" (assumes {', '.join(sorted(claim['assumptions']))})"
        statement = replace(statement, text=text)
    else:
        statement = replace(statement, text="")
    return statement, trace
