"""Asks the checkers that other modules own, and reports what they said in their own words.

No rule of any domain lives here. Each function maps a checker's sealed record to claim codes of its
recipe. Everything else in that record is passed on unchanged, by digest and reason code.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cache
from math import ceil
from pathlib import Path
from types import ModuleType
from typing import Any

from fzkml_common import ContractError, Record, canonical, payload_digest, sha256


@dataclass
class Checked:
    """What one checker said, and which claim codes that supports or refutes."""

    name: str
    code: str
    outcome: str
    reasons: list[str]
    record: Record | None = None
    holds: set[str] = field(default_factory=set)
    refutes: set[str] = field(default_factory=set)
    missing: set[str] = field(default_factory=set)
    contradictions: set[str] = field(default_factory=set)
    disputed: set[str] = field(default_factory=set)
    """Claims that evidence speaks both for and against."""
    not_shown: set[str] = field(default_factory=set)
    assumptions: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Inputs:
    evidence: dict[str, list[Record]]
    settings: dict[str, Any]
    target: str | None
    actor: dict[str, str]
    now: str
    is_revoked: Callable[[str], bool] = lambda _: False
    claim: str | None = None

    def one(self, role: str) -> Record:
        return self.evidence[role][0]

    def maybe(self, role: str) -> Record | None:
        found = self.evidence.get(role)
        return found[0] if found else None

    @property
    def sealing(self) -> dict[str, Any]:
        return {"actor": self.actor, "created_at": self.now}


def module(name: str) -> ModuleType:
    """``formal`` and ``conformance`` live outside ``src``, so the host decides whether they are there."""
    try:
        return importlib.import_module(name)
    except ImportError:
        raise ContractError("checker_unavailable") from None


@cache
def code_of(name: str) -> str:
    """Digest of a checker's Python files, so a finding names the exact checker."""
    folder = Path(str(module(name).__file__)).parent
    files = sorted(folder.glob("*.py"))
    return sha256(canonical([[path.name, sha256(path.read_bytes())] for path in files]))


def _said(name: str, record: Record, **more: Any) -> Checked:
    decision = record["envelope"]["decision"]
    return Checked(name, code_of(name), decision["outcome"], list(decision["reasons"]), record, **more)


def _each(name: str, records: Iterable[Record], check: Callable[[Record], Checked]) -> list[Checked]:
    """One answer per record. A checker that refuses its input has said so, and that is the answer."""
    found = []
    for record in records:
        try:
            found.append(check(record))
        except ContractError as error:
            found.append(Checked(name, code_of(name), "REFUSED", [error.code], missing={error.code}))
    return found


# Arithmetic and aggregation (#29)

def _graded(inputs: Inputs, claim: str, *, recorded_verification: bool = False) -> list[Checked]:
    def check(run: Record) -> Checked:
        report = module("conformance").seal_report(inputs.one("suite"), run, **inputs.sealing)
        body = report["payload"]
        axes = {row["axis"]: row["status"] for row in body["axes"]}
        status = axes["arithmetic"]
        said = _said("conformance", report, not_shown={"other_inputs", "protocol_security"})
        if status == "agrees":
            said.holds.add(claim)
        elif status == "disagrees":
            said.refutes |= {claim, "correct_for_all_inputs", "implementation_proved"}
        else:
            said.missing.add(f"arithmetic_{status}")
        # The envelope names the axes only. Which kind of case failed is in the report itself.
        said.reasons += {row["code"] for row in body["problems"]}
        if "suppliers_disagree" in said.reasons:
            said.contradictions.add("suppliers_disagree")
            said.disputed.add(claim)
        if recorded_verification:
            recorded = "reported_verification_agrees_on_named_cases"
            receipts = run["payload"]["receipts"]
            if any(inputs.is_revoked(row[field]) for row in receipts for field in ("relation", "key", "verifier")):
                said.missing.add("verification_evidence_withdrawn")
            elif axes["proof_verification"] == "agrees":
                said.holds.add(recorded)
            elif axes["proof_verification"] == "disagrees":
                said.refutes.add(recorded)
            else:
                said.missing.add(f"verification_{axes['proof_verification']}")
        return said

    return _each("conformance", inputs.evidence["run"], check)


def arithmetic(inputs: Inputs) -> list[Checked]:
    return _graded(inputs, "agrees_on_all_named_cases",
                   recorded_verification=inputs.claim == "reported_verification_agrees_on_named_cases")


def aggregation(inputs: Inputs) -> list[Checked]:
    if inputs.one("suite")["payload"]["contract"]["id"] != "protected-aggregation":
        raise ContractError("not_an_aggregation_suite")
    found = _graded(inputs, "sum_correct_on_named_cases")

    def views(case: Record) -> Checked:
        source = case["payload"]["source"]
        build = inputs.one("run")["payload"]["implementation"]
        identity = (source["repository"], source["commit"])
        implementation = (build["id"], build["revision"], build["digest"])
        # A host may name the exact source-to-build correspondence when a
        # conformance implementation uses an ID other than a repository.
        if (source["commit"] is None or
                (identity != implementation[:2] and
                 inputs.settings.get("observer_source") != (*identity, *implementation))):
            raise ContractError("observer_source_mismatch")
        said = _privacy(case, inputs)
        body = said.record["payload"] if said.record else {}
        codes = {row["code"] for row in body["findings"]}
        claimed = [row for row in body["matrix"] if row["claimed"]]
        claim = "claimed_observers_see_no_share_sum"
        if any(row["exposed"] for row in claimed):
            said.refutes |= {claim, "output_is_private", "hiding_proved"}
        elif body["status"] == "consistent" and claimed:
            said.holds.add(claim)
        if codes & {"aggregation_is_not_differential_privacy", "mechanism_or_accountant_missing"}:
            said.refutes.add("differentially_private")
        said.holds.discard("accounting_consistent")
        said.refutes.discard("accounting_consistent")
        return said

    return found + _each("privacy", inputs.evidence.get("case", []), views)


# Privacy (#28)

def _privacy(case: Record, inputs: Inputs) -> Checked:
    body = module("privacy").seal_assessment(case, **inputs.sealing)
    payload = body["payload"]
    said = _said("privacy", body, assumptions=set(payload["conditions"]),
                 not_shown={"implementation", "independent_review"})
    if payload["status"] == "refused":
        said.refutes |= {"accounting_consistent", "system_is_private"}
    elif payload["status"] == "incomplete":
        said.missing |= {row["code"] for row in payload["findings"]}
    elif payload["claim"] == "differential_privacy":
        said.holds.add("accounting_consistent")
    else:
        said.missing.add("no_accounting_to_check")
    return said


def privacy_case(inputs: Inputs) -> list[Checked]:
    return _each("privacy", inputs.evidence["case"], lambda case: _privacy(case, inputs))


# Proof checkers (#30)

def proof(inputs: Inputs) -> list[Checked]:
    def check(receipt: Record) -> Checked:
        record = module("formal").seal_conclusion(
            inputs.one("statement"), receipt, inputs.one("graph"),
            correspondence=inputs.maybe("correspondence"), **inputs.settings, **inputs.sealing)
        body = record["payload"]
        said = _said(
            "formal", record,
            assumptions={row["name"] for row in body["assumptions"]},
            not_shown={"compiled_artifact", *(row["code"] for row in body["unresolved"])},
        )
        if "statement_refuted" in body["problems"]:
            said.refutes |= {"theorem_checked", "no_counterexample_in_range", "implementation_proved"}
        elif body["level"] == "checked_theorem":
            said.holds.add("theorem_checked")
            if body["transfer"] == "awaiting_review_confirmation" and body["correspondence_state"] == "review_cited":
                said.holds.add("correspondence_argued")
        elif body["level"] == "bounded_search":
            said.holds.add("no_counterexample_in_range")
        else:
            said.missing |= set(body["problems"]) or {f"level_{body['level']}"}
        return said

    return _each("formal", inputs.evidence["receipt"], check)


# Claims and assumptions (#16)

def claims(inputs: Inputs) -> list[Checked]:
    graphs = module("claim_graph")

    def check(record: Record) -> Checked:
        # Without a list of controllers nothing counts as reproduced, which is the safe answer.
        configured = dict(inputs.settings)
        host_revoked = configured.pop("revoked", lambda _: False)
        found = graphs.assess(
            graphs.Graph(record["payload"]["nodes"], record["payload"]["edges"]), inputs.target, inputs.now,
            revoked=lambda key: inputs.is_revoked(key) or host_revoked(key), **configured,
        )
        said = Checked("claim_graph", code_of("claim_graph"), "NO_DECISION", sorted(found.reasons),
                       assumptions=set(found.conditions), not_shown={"independent_acceptance"})
        for claim, holds in (("supported_under_assumptions", found.supported), ("reproduced", found.reproduced),
                             ("observed", found.observed), ("stated", found.stated)):
            if holds:
                said.holds.add(claim)
        if "conflicting_evidence" in found.reasons:
            said.contradictions.add("conflicting_evidence")
            said.disputed |= {"supported_under_assumptions", "reproduced", "observed"}
        elif not found.supported:
            said.missing |= set(found.reasons)
        return said

    return _each("claim_graph", inputs.evidence["graph"], check)


# Experiments (#32)

_FINDING = {"supported": {"better": "better_as_registered", "not_worse": "not_worse_as_registered"},
            "not_shown": {"better": "no_difference_shown", "not_worse": "no_difference_shown"},
            "worse": {"better": "worse_as_registered", "not_worse": "worse_as_registered"}}


def experiment(inputs: Inputs) -> list[Checked]:
    experiments = module("experiments")

    def check(registration: Record) -> Checked:
        card = experiments.seal_card(registration, inputs.evidence["run"], **inputs.settings, **inputs.sealing)
        body, plan = card["payload"], registration["payload"]
        kind = plan["hypothesis"]["kind"]
        said = _said("experiments", card, not_shown={"learning_validity", "other_populations", "privacy"})
        claim = _FINDING.get(body["finding"], {}).get(kind)
        if claim is None:
            said.missing |= {f"finding_{body['finding']}", *body["problems"]}
            return said
        tested = [cell for cell in plan["cells"] if cell["split"] == "test"]
        # The widest sentence that the plan allows. The checker decides whether it is within scope.
        refused = experiments.check_claim({
            "schema_version": "1.0.0", "card": payload_digest(body), "text": claim,
            "endpoint": next(row["id"] for row in plan["endpoints"] if row["primary"]),
            "direction": {"better_as_registered": "better", "not_worse_as_registered": "not_worse",
                          "worse_as_registered": "worse"}.get(claim, "no_difference_shown"),
            "sites": sorted({cell["site"] for cell in tested}), "subgroups": [],
            "time": plan["population"]["time"]["test"], "about": "this_synthetic_population",
        }, body, plan)
        if refused:
            said.missing |= set(refused)
        else:
            said.holds.add(claim)
        if claim == "worse_as_registered":
            said.refutes |= {"better_as_registered", "not_worse_as_registered", "arms_equal"}
        return said

    return _each("experiments", inputs.evidence["registration"], check)


# Unsafe Rust (#33)

def unsafe_change(inputs: Inputs) -> list[Checked]:
    name = "os_assurance.unsafe_review"

    def check(head: Record) -> Checked:
        record = module(name).assess(
            inputs.one("base"), head, created_at=inputs.now, reviews=inputs.evidence.get("review", []),
            context=inputs.maybe("context"), **inputs.settings)
        body = record["payload"]
        said = _said(name, record, not_shown={"soundness", "safe_code_the_sites_rely_on"})
        facts, touched = body["facts"], bool(body["added"] or body["removed"])
        if not facts["inventory_complete"]:
            said.missing.add("inventory_incomplete")
        else:
            said.holds.add("sites_inventoried")
            if not touched:
                said.holds.add("no_unsafe_change")
        if touched:
            said.refutes.add("no_unsafe_change")
        if "reviewer_rejected" in said.reasons:
            said.refutes |= {"sites_independently_reviewed", "code_is_sound", "memory_safe"}
        elif facts["independent_review"]:
            said.holds.add("sites_independently_reviewed")
        elif touched:
            said.missing |= set(said.reasons)
        return said

    return _each(name, inputs.evidence["head"], check)


# Kernel, boot and isolation (#34, #35)

def isolation(inputs: Inputs) -> list[Checked]:
    boot, controls = module("os_assurance.boot"), module("os_assurance.isolation")
    boards = {"boards": inputs.settings.get("boards")}
    if inputs.target not in controls.CONTROLS:
        raise ContractError("unknown_control")

    def level(run: Record) -> Checked:
        record = boot.classify(run, created_at=inputs.now, **boards)
        reached = record["payload"]["level"]
        said = _said("os_assurance.boot", record, not_shown=set(record["payload"]["exclusions"]))
        if reached in ("KERNEL_ENTRY", "FUNCTIONAL_MILESTONES", "PHYSICAL_OBSERVATION"):
            said.holds.add("kernel_entered")
        else:
            said.missing.add("kernel_not_reached")
        return said

    def table(run: Record) -> Checked:
        body = run["payload"]
        seen = inputs.evidence.get("observation", [])
        profiles = {row["payload"]["device_profile"] for row in seen} - {None}
        record = controls.matrix(
            kernel=body["kernel"]["built"], machine=boot.machine_name(body), environment=body["environment"],
            device_profile=min(profiles, default=None), created_at=inputs.now, observations=seen, runs=[run],
            specified=inputs.maybe("specification"), **boards)
        row = next((r for r in record["payload"]["controls"] if r["control"] == inputs.target), None)
        said = _said("os_assurance.isolation", record, not_shown={"other_controls", "other_machines"})
        if row is None:
            said.missing.add("control_not_checked_here")
            return said
        if row["state"] == "FAILED":
            said.refutes |= {"control_demonstrated", "control_independently_verified", "kernel_isolates"}
            held = any(r["payload"]["control"] == inputs.target and r["payload"]["result"] == "HELD" for r in seen)
            if held:
                said.contradictions.add("held_and_violated")
                said.disputed |= {"control_demonstrated", "control_independently_verified"}
        elif row["state"] in ("DEMONSTRATED", "INDEPENDENTLY_VERIFIED"):
            said.holds.add("control_demonstrated")
            if row["state"] == "INDEPENDENTLY_VERIFIED":
                said.holds.add("control_independently_verified")
        else:
            said.missing |= set(row["reasons"])
        if body["environment"] != "physical":
            said.not_shown.add("physical_hardware")
        return said

    runs = inputs.evidence["run"]
    return [*_each("os_assurance.boot", runs, level), *_each("os_assurance.isolation", runs, table)]


# Hosted and native (#36)

_NO_OBSTACLE = {"no_board_evidence", "backend_kind_differs", "resources_measured_differently"}


def parity(inputs: Inputs) -> list[Checked]:
    name = "os_assurance.conformance"
    machines = {record["envelope"]["digest"]: record for record in inputs.evidence["machine"]}

    def check(native: Record) -> Checked:
        machine = machines.get(native["payload"]["machine_evidence"])
        if machine is None:
            raise ContractError("machine_evidence_required")
        record = module(name).compare(inputs.one("hosted"), native, machine=machine, created_at=inputs.now,
                                      **inputs.settings)
        body = record["payload"]
        gaps = {gap for gap in body["gaps"] if not gap.startswith("upstream_")}
        said = _said(name, record, not_shown={"other_cases", *(gaps & _NO_OBSTACLE)})
        if body["environment"] != "physical":
            said.not_shown.add("physical_hardware")
        if gaps - _NO_OBSTACLE:
            said.missing |= gaps - _NO_OBSTACLE
        elif body["agreement"] == "EQUAL":
            said.holds.add("equal_on_this_case")
        if body["agreement"] == "DIFFERENT":
            # A difference counts against parity even where a gap would keep an equal result from counting.
            said.refutes |= {"equal_on_this_case", "native_verified"}
            if not gaps - _NO_OBSTACLE:
                said.holds.add("differs_on_this_case")
        elif "equal_on_this_case" in said.holds:
            said.refutes.add("differs_on_this_case")
        return said

    return _each(name, inputs.evidence["native"], check)


# Which subject and revision the evidence itself names

def implementation(inputs: Inputs) -> tuple[str, str | None]:
    found = {
        (build["id"], build["revision"], build["digest"])
        for run in inputs.evidence["run"] for build in (run["payload"]["implementation"],)
    }
    if len(found) != 1:
        raise ContractError("evidence_about_different_subjects")
    subject, revision, _ = found.pop()
    return subject, revision


def specified(inputs: Inputs) -> tuple[str, str | None]:
    source = inputs.one("graph")["payload"]["source"]
    return source["repository"], source["commit"]


def claimed(inputs: Inputs) -> tuple[str, str | None]:
    nodes = {node["id"]: node for node in inputs.one("graph")["payload"]["nodes"]}
    node = nodes.get(inputs.target or "")
    if node is None or node["kind"] != "proposition":
        raise ContractError("unknown_claim")
    return node["scope"]["subject"], node["scope"]["revision"]


def registered(inputs: Inputs) -> tuple[str, str | None]:
    subject = inputs.one("registration")["envelope"]["subject"]
    return subject["id"], subject["digest"]


def privacy_source(inputs: Inputs) -> tuple[str, str | None]:
    source = inputs.one("case")["payload"]["source"]
    return source["repository"], source["commit"]


def inventoried(inputs: Inputs) -> tuple[str, str | None]:
    body = inputs.one("head")["payload"]
    return body["repository"], body["commit"]


def booted(inputs: Inputs) -> tuple[str, str | None]:
    return module("os_assurance.acceptance").OS, inputs.one("run")["payload"]["source_commit"]


def upstream(inputs: Inputs) -> tuple[str, str | None]:
    body = inputs.one("hosted")["payload"]["upstream"]
    return body["repository"], body["revision"]


# Pure calculations

_STEP = 10**12

def compute(operation: str, given: list[str]) -> tuple[str, list[str], str]:
    """(state, value, checker) for one listed calculation, by the code that owns it. Nothing else can be named."""
    numbers = [int(item) for item in given]
    if operation == "log_ratio_upper":
        if len(numbers) != 2 or not 0 < numbers[0] < numbers[1] <= 1_000_000:
            return "rejected", [], "privacy"
        # Above ln(b/a), rounded up to a millionth of a millionth: numerator, then denominator.
        found = module("privacy").log_ratio_upper(*numbers)
        return "value", [str(ceil(found * _STEP)), str(_STEP)], "privacy"
    if operation == "round":
        reading = module("conformance.reading")
        if len(numbers) != 2 or numbers[1] <= 0:
            return "rejected", [], "conformance"
        return "value", [str(reading.nearest_even(*numbers))], "conformance"
    answer = module("conformance").AggregationReading()(operation, given)
    return answer["state"], answer["value"], "conformance"
