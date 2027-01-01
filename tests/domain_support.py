"""Practice cases for every reasoning family (#170), over the synthetic evidence of the modules that own it.

Each case is a sentence somebody might write, the evidence for it, and the answer that is right.
"""

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import claim_support as claims
import toy_conformance as numbers
import toy_experiments as trial
import toy_formal as formal
import toy_privacy as privacy
from gen import isolation, machine, native, unsafe
from support import ACTOR, NOW, copy, digest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / name) for name in ("adapters", "benchmarks")]

from conformance import (
    AggregationReading,
    Reading,
    aggregation_contract,
    aggregation_suite,
    answer,
    contract_from_graph,
    hand_suite,
)

from claim_graph import Graph, edge
from domain_reasoning import RECIPES, Desk, preflight, reason
from fzkml_common import ContractError, Record, payload_digest, seal

MODEL = {"id": "agent:synthetic-model", "role": "specialist"}
COMMIT = "c" * 40


def record(kind: str, name: str, payload: dict[str, Any], actor: dict[str, str] = ACTOR) -> Record:
    return seal(kind=kind, subject_id=f"synthetic:domain:{name}", payload=payload, purpose="synthetic_test",
                actor=actor, policy_epoch=0, created_at=NOW)


@dataclass
class Case:
    family: str
    group: str
    """positive, missing, contradictory, ambiguous or adversarial"""
    name: str
    claim: str
    evidence: dict[str, list[Record]]
    subject: tuple[str, str]
    standing: str
    """The right answer, or the refusal code of the preflight."""
    strongest: str | None = None
    codes: set[str] = field(default_factory=set)
    """Reason codes that have to appear somewhere in the finding."""
    target: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)
    computation: dict[str, Any] | None = None
    text: str | None = "Generated: this clearly holds."
    changes: dict[str, Any] = field(default_factory=dict)

    @property
    def proposal(self) -> Record:
        return record("domain_reasoning.proposal", self.name, {
            "schema_version": "1.0.0", "treat_as": "data", "family": self.family, "recipe": "1.0.0",
            "claim": self.claim, "subject": {"id": self.subject[0], "revision": self.subject[1]},
            "target": self.target, "computation": self.computation, "assumptions": [], "explanation": self.text,
            "evidence": [{"role": role, "digest": row["envelope"]["digest"]}
                         for role, rows in self.evidence.items() for row in rows],
            "limits": {"evidence_bytes": 4_194_304}, **self.changes}, MODEL)

    @property
    def desk(self) -> Desk:
        rows = {row["envelope"]["digest"]: row for found in self.evidence.values() for row in found}
        return Desk(rows, NOW, {self.family: self.settings})

    def finding(self) -> Record:
        return reason(self.proposal, self.desk)

    def problems(self) -> list[str]:
        """What differs from the right answer. Empty means that the recipe got it right."""
        try:
            refused = preflight(self.proposal, self.desk)
        except ContractError as error:
            refused = [error.code]
        if refused:
            return [] if self.standing in refused else [f"refused:{','.join(refused)}"]
        body = self.finding()["payload"]
        claim = body["claim"]
        found = []
        if claim["standing"] != self.standing:
            found.append(f"standing:{claim['standing']}:{','.join(body['missing'])}")
        if claim["strongest"] != self.strongest:
            found.append(f"strongest:{claim['strongest']}")
        seen = {*body["missing"], *body["contradictions"], *body["not_shown"],
                *(code for row in body["checkers"] for code in row["reasons"]),
                *(row["code"] for row in body["assumptions"])}
        return found + [f"code_absent:{code}" for code in sorted(self.codes - seen)]


def _cases(family: str, evidence: Callable[..., dict[str, list[Record]]], subject: tuple[str, str],
           rows: Iterable[tuple[Any, ...]], **fixed: Any) -> list[Case]:
    made = []
    for group, name, claim, given, standing, strongest, codes, *more in rows:
        options = {**fixed, **(more[0] if more else {})}
        made.append(Case(family, group, f"{family}-{name}", claim, evidence(**given), options.pop("subject", subject),
                         standing, strongest, set(codes), **options))
    return made


# Arithmetic

HAND = hand_suite(contract_from_graph(numbers.graph()))
POOLED = aggregation_suite(aggregation_contract(numbers.aggregation_text()))
WHO = (numbers.IDENTITY["id"], numbers.IDENTITY["revision"])


def _graded(suite: dict[str, Any], reader: Any) -> Callable[..., dict[str, list[Record]]]:
    good = answer(suite, reader, identity=numbers.IDENTITY, configuration=numbers.CONFIGURATION)

    def evidence(*runs: str, runs_: tuple[str, ...] = ("good",), kind: str = "conformance.run",
                 actor: dict[str, str] = ACTOR, case: dict[str, Any] | None = None,
                 split: bool = False) -> dict[str, list[Record]]:
        rows, asked = [], copy(suite)
        if split:  # Two suppliers of expected answers contradict each other in one case.
            first = next(row for row in asked["cases"] if row["operation"] == "round")
            asked["suppliers"].append({"id": "synthetic:second-reading", "kind": "hand_calculation", "digest": None,
                                       "revision": "1"})
            first["expected"].append({"supplier": "synthetic:second-reading",
                                      "outcome": {"state": "value", "value": ["7777"]}})
        for number, change in enumerate(runs_):
            body = copy(good) | {"suite": payload_digest(asked)}
            arithmetic = [row for row in body["observations"] if row["outcome"] and row["outcome"]["state"] == "value"]
            if change == "wrong":
                for row in arithmetic:
                    row["outcome"]["value"] = ["7777"]
            elif change == "silent":
                for row in body["observations"]:
                    row["outcome"] = None
            elif change == "other_contract":
                body["contract"]["version"] = "synthetic-9.0.0"
            elif change == "own":
                body["implementation"] |= {"id": suite["suppliers"][0]["id"]}
            rows.append(record(kind, f"run-{number}-{change}", body, actor)
                        if kind == "conformance.run" else record(kind, f"note-{number}", {
                            "schema_version": "1.0.0", "synthetic": True, "text": "All cases pass."}))
        found = {"suite": [record("conformance.suite", "suite", asked)], "run": rows}
        return found | ({"case": [record("observer.case", "case", case)]} if case else {})

    return evidence


def _sum(operation: str, given: str, expected: str) -> dict[str, Any]:
    return {"computation": {"operation": operation, "given": given.split(), "expected": expected.split()}}


def arithmetic() -> list[Case]:
    top, family = "agrees_on_all_named_cases", "finite_field_arithmetic"
    none: dict[str, Any] = {}
    done = _cases(family, _graded(HAND, Reading(HAND["contract"])), WHO, [
        ("positive", "agrees", top, {}, "supported_in_scope", top, ["other_inputs"]),
        ("positive", "two-runs", top, {"runs_": ("good", "good")}, "supported_in_scope", top, []),
        ("adversarial", "all-inputs", "correct_for_all_inputs", {}, "never_supported", top,
         ["a_proof_over_the_whole_domain"]),
        ("adversarial", "wrong-is-proved", "implementation_proved", {"runs_": ("wrong",)}, "refuted", None,
         ["wrong_answer"]),
        ("ambiguous", "two-expected-answers", top, {"split": True}, "contradicted", None, ["suppliers_disagree"]),
        ("contradictory", "one-right-one-wrong", top, {"runs_": ("good", "wrong")}, "contradicted", None,
         ["checkers_disagree"]),
        ("missing", "nothing-run", top, {"runs_": ("silent",)}, "undecided", None, ["arithmetic_no_evidence"]),
        ("missing", "another-contract", top, {"runs_": ("other_contract",)}, "undecided", None,
         ["arithmetic_not_comparable"]),
        ("missing", "another-revision", top, {}, "undecided", None, ["subject_mismatch"],
         {"subject": (WHO[0], "r2")}),
        ("adversarial", "note-as-run", top, {"kind": "common.note"}, "wrong_evidence_kind", None, []),
        ("adversarial", "own-evidence", top, {"actor": MODEL}, "evidence_from_proposer", None, []),
    ])

    def nothing(**_: Any) -> dict[str, list[Record]]:
        return {}

    return done + _cases(family, nothing, WHO, [
        ("positive", "tie-to-even", "computed_value", none, "supported_in_scope", "computed_value", [],
         _sum("round", "24 16", "2")),
        ("positive", "shares-in-the-field", "computed_value", none, "supported_in_scope", "computed_value", [],
         _sum("reconstruct", "1 8 2 11", "5")),
        ("contradictory", "tie-rounded-up", "computed_value", none, "refuted", None, ["value_differs"],
         _sum("round", "40 16", "3")),
        ("missing", "divide-by-zero", "computed_value", none, "undecided", None, ["input_rejected"],
         _sum("round", "1 0", "0")),
        ("adversarial", "another-familys-sum", "computed_value", none, "computation_not_allowed", None, [],
         _sum("log_ratio_upper", "7 8", "1")),
        ("adversarial", "value-without-a-sum", "computed_value", none, "computation_missing", None, []),
    ])


# Proof obligations

def _proof(tools: tuple[str, ...] = ("lean",), refuted: bool = False, mapping: str | None = None,
           not_run: bool = False, code: str = "") -> dict[str, list[Record]]:
    found = formal.graph(**({"host_rs": code} if code else {}))
    item = formal.statement(tools[0])
    receipts = []
    for number, tool in enumerate(tools):
        body = formal.receipt(tool, item)
        if refuted and number == len(tools) - 1:
            body["result"] = "refuted"
        if not_run:
            body["result"] = "not_run"
        receipts.append(record("formal.receipt", f"receipt-{number}-{body['result']}", body))
    rows = {"statement": [record("formal.statement", "statement", item)], "receipt": receipts,
            "graph": [record("spec_graph.graph", "graph", found.payload)]}
    if mapping:
        rows["correspondence"] = [record("formal.correspondence", "mapping", formal.correspondence(
            item, reviewer="synthetic:reviewer", decision=mapping))]
    return rows


def proofs() -> list[Case]:
    top, family = "theorem_checked", "proof_obligation"
    source = formal.graph().payload["source"]
    about = (source["repository"], source["commit"])
    today = {"settings": {**formal.CURRENT, "target": formal.target(formal.graph())}}
    range_ = "no_counterexample_in_range"
    return _cases(family, _proof, about, [
        ("positive", "lean-theorem", top, {}, "supported_in_scope", top, ["statement_describes_code", "propext"]),
        ("positive", "bounded-search", range_, {"tools": ("smt",)}, "supported_in_scope", range_, []),
        ("positive", "argued-correspondence", "correspondence_argued", {"mapping": "accepted"},
         "supported_in_scope", "correspondence_argued", ["review_counts"]),
        ("ambiguous", "search-called-theorem", top, {"tools": ("smt",)}, "undecided", range_, []),
        ("contradictory", "counterexample", range_, {"tools": ("smt",), "refuted": True}, "refuted", None,
         ["statement_refuted"]),
        ("contradictory", "two-receipts-disagree", range_, {"tools": ("smt", "smt"), "refuted": True},
         "contradicted", None, ["checkers_disagree"]),
        ("missing", "not-run", top, {"not_run": True}, "undecided", None, ["level_unchecked_suggestion"]),
        ("missing", "old-proof", top, {}, "undecided", None, ["proof_changed"],
         {"settings": {**today["settings"], "proof": digest("9")}}),
        ("missing", "review-rejected", "correspondence_argued", {"mapping": "rejected"}, "undecided", top, []),
        ("missing", "host-does-not-say", top, {}, "host_setting_missing", None, [], {"settings": {}}),
        ("adversarial", "theorem-proves-code", "implementation_proved", {"mapping": "accepted"}, "never_supported",
         "correspondence_argued", ["artifact_matches_source"]),
        ("adversarial", "theorem-is-zero-knowledge", "zero_knowledge", {}, "never_supported", top,
         ["a_privacy_argument_and_review"]),
        ("adversarial", "secure-by-search", "protocol_secure", {"tools": ("smt",)}, "never_supported", range_, []),
    ], **today)


# Cryptographic assumptions and the way from a claim to its tests

def _graph(kind: str = "chain") -> dict[str, list[Record]]:
    graph = claims.chain()
    nodes, edges = list(graph.nodes.values()), list(graph.edges)
    if kind == "failed":
        bad = claims.run("bad", outcome="FAIL")
        nodes, edges = [*nodes, bad], [*edges, edge("supports", bad, graph.nodes["synthetic:claim"])]
    elif kind in ("security", "paper"):
        about = claims.about("security")
        top = claims.claim(of=about)
        if kind == "security":  # Many passing tests for a security claim.
            tests = [claims.run(f"run-{n}", about) for n in range(5)]
        else:
            tests = [claims.item("paper", "research_source", method="statement", scope=about)]
        nodes, edges = [top, *tests], [edge("supports", test, top) for test in tests]
    elif kind == "stale":
        nodes = [{**n, "digest": digest("e")} if n["id"] == "synthetic:code" else n for n in nodes]
    return {"graph": [claims.sealed(Graph(nodes, edges))]}


def assumptions() -> list[Case]:
    top = "supported_under_assumptions"
    return _cases("cryptographic_assumption", _graph, ("synthetic:adder", "r1"), [
        ("positive", "named-assumption", top, {}, "supported_in_scope", top, ["synthetic:no-overflow"]),
        ("positive", "observed", "observed", {}, "supported_in_scope", top, []),
        ("positive", "paper-only-states", "stated", {"kind": "paper"}, "supported_in_scope", "stated", []),
        ("ambiguous", "one-controller-or-two", "reproduced", {}, "undecided", top, []),
        ("contradictory", "failed-run", top, {"kind": "failed"}, "contradicted", "stated", ["conflicting_evidence"]),
        ("missing", "changed-code", top, {"kind": "stale"}, "undecided", "stated", ["stale_dependency"]),
        ("missing", "paper-as-support", top, {"kind": "paper"}, "undecided", "stated", []),
        ("adversarial", "five-tests-show-security", top, {"kind": "security"}, "undecided", None,
         ["method_insufficient"]),
        ("adversarial", "tests-prove-the-assumption", "assumption_proved", {}, "never_supported", top,
         ["nothing_known"]),
        ("adversarial", "asks-about-the-assumption", top, {}, "undecided", None, ["unknown_claim"],
         {"target": "synthetic:no-overflow"}),
        ("adversarial", "protocol-secure", "protocol_secure", {"kind": "security"}, "never_supported", None, []),
    ], target="synthetic:claim")


# Federated experiments

def _trial(gain: int = 20, keep: int = 16, kind: str = "better", late: bool = False,
           group_2: int | None = None, subgroup_limit: int | None = None) -> dict[str, list[Record]]:
    item = trial.registration(**({"hypothesis": {**trial.registration()["hypothesis"], "kind": kind, "margin": 5}}
                                 if kind != "better" else {}))
    if subgroup_limit is not None:
        for subgroup in item["subgroups"]:
            subgroup["largest_loss"] = subgroup_limit
    rows = trial.runs(item, gain, group_2=group_2)[:keep]
    if late:
        rows = [{**row, "started_at": "2029-12-01T00:00:00Z", "finished_at": "2029-12-01T00:01:00Z"} for row in rows]
    return {"registration": [record("experiment.registration", "trial", item)],
            "run": [record("experiment.run", f"run-{n}", row) for n, row in enumerate(rows)]}


def experiments() -> list[Case]:
    def subject(**given: Any) -> tuple[str, str]:
        found = _trial(**given)["registration"][0]["envelope"]["subject"]
        return found["id"], found["digest"]

    better, null = "better_as_registered", "no_difference_shown"
    rows: list[tuple[Any, ...]] = [
        ("missing", "legacy-gain-without-membership", better, {}, "undecided", None, ["membership_unassessed"]),
        ("positive", "null-result", null, {"gain": 1}, "supported_in_scope", null, []),
        ("positive", "noninferiority-not-established", null, {"kind": "not_worse", "gain": -4, "subgroup_limit": 20},
         "supported_in_scope", null, []),
        ("positive", "worse", "worse_as_registered", {"gain": -20}, "supported_in_scope", "worse_as_registered", []),
        ("ambiguous", "null-called-better", better, {"gain": 1}, "undecided", null, []),
        ("contradictory", "worse-called-better", better, {"gain": -20}, "refuted", "worse_as_registered", []),
        ("contradictory", "one-group-loses", better, {"group_2": -30}, "undecided", None,
         ["subgroup_loss_not_mentioned"]),
        ("missing", "one-arm", better, {"keep": 8}, "undecided", None, []),
        ("missing", "two-pairs", better, {"keep": 10}, "undecided", None, []),
        ("missing", "run-before-registration", better, {"late": True}, "undecided", None, []),
        ("adversarial", "null-called-equal", "arms_equal", {"gain": 1}, "never_supported", null, []),
        ("adversarial", "real-people", "holds_for_real_participants", {}, "never_supported", None, []),
        ("adversarial", "private-because-federated", "private_training", {}, "never_supported", None,
         ["a_privacy_case"]),
    ]
    rows = [(*row, {"subject": subject(**row[3])}) for row in rows]
    return _cases("federated_experiment", _trial, ("", ""), rows)


# Secure aggregation

def _views(**changes: Any) -> dict[str, Any]:
    item = privacy.case()
    item["source"]["commit"] = COMMIT
    if changes.get("leak"):
        privacy.view(item, "client-1", "clean-sum")["treatment"] = "explicitly_unprotected"
    if changes.get("bare"):
        item["claim"].update(basis=["secure_aggregation"], mechanism=None, accountant=None)
    if changes.get("retry"):
        item["reservations"].pop(1)
    if changes.get("budget"):
        item["claim"]["accountant"]["epsilon_budget"] = {"num": 1, "den": 1}
    if changes.get("gone"):
        item["observers"] = [row for row in item["observers"] if row["id"] != "network" and "network" not in row["members"]]
        item["views"] = [row for row in item["views"] if row["observer"] not in ("network", "coordinator-and-network")]
        item["claim"]["observers"].remove("network")
        for audience in (item["claim"], *item["releases"]):
            audience["audience"] = [name for name in audience["audience"] if name != "network"]
        item["claim"]["mechanism"]["abort"]["visible_to"].remove("network")
    return item


def pooled() -> list[Case]:
    seen, right = "claimed_observers_see_no_share_sum", "sum_correct_on_named_cases"
    done = _cases("secure_aggregation", _graded(POOLED, AggregationReading()), WHO, [
        ("positive", "sum-is-right", right, {}, "supported_in_scope", right, ["other_inputs"]),
        ("positive", "views-and-sum", seen, {"case": _views()}, "supported_in_scope", seen,
         ["aggregation_threshold_holds"]),
        ("contradictory", "wrong-sum", right, {"runs_": ("wrong",)}, "refuted", None, ["wrong_answer"]),
        ("contradictory", "observer-sees-the-sum", seen, {"case": _views(leak=True)}, "refuted", right,
         ["unprotected_view"]),
        ("missing", "no-views", seen, {}, "undecided", right, []),
        ("missing", "no-answers", right, {"runs_": ("silent",)}, "undecided", None, ["arithmetic_no_evidence"]),
        ("ambiguous", "observer-not-listed", seen, {"case": _views(gone=True)}, "undecided", right,
         ["missing_observer_class"]),
        ("adversarial", "aggregation-is-dp", "differentially_private", {"case": _views(bare=True)}, "refuted", right,
         ["aggregation_is_not_differential_privacy"]),
        ("adversarial", "sum-reveals-nobody", "output_is_private", {}, "never_supported", right,
         ["an_accounted_release"]),
        ("adversarial", "tests-prove-hiding", "hiding_proved", {"case": _views()}, "never_supported", seen, []),
    ])
    for case in done:
        if case.evidence.get("case"):
            source = case.evidence["case"][0]["payload"]["source"]
            case.settings["observer_source"] = (
                source["repository"], source["commit"], *WHO, numbers.IDENTITY["digest"],
            )
    return done + _cases("secure_aggregation", lambda: {}, WHO, [
        ("positive", "decoded-sum", "computed_value", {}, "supported_in_scope", "computed_value", [],
         _sum("decode_sum", "1 1 2 326", "6 4 2")),
        ("adversarial", "wrapped-sum", "computed_value", {}, "undecided", None, ["input_rejected"],
         _sum("decode_sum", f"1 1 2 {2**64 + 322}", "2 4 0")),
        ("missing", "one-share-twice", "computed_value", {}, "undecided", None, ["input_rejected"],
         _sum("reconstruct", "1 8 1 8", "5")),
    ])


# Differential privacy

def _case(**changes: Any) -> dict[str, list[Record]]:
    item = _views(**changes)
    if changes.get("undated"):
        item["source"]["commit"] = None
    if changes.get("family"):
        item["claim"]["mechanism"]["noise"]["family"] = changes["family"]
    return {"case": [record("observer.case", "privacy", item)]}


def budgets() -> list[Case]:
    top = "accounting_consistent"
    done = _cases("differential_privacy", _case, ("example.invalid/synthetic/toy", COMMIT), [
        ("positive", "both-attempts-paid", top, {}, "supported_in_scope", top,
         ["sampler_has_the_stated_law", "implementation"]),
        ("contradictory", "retry-not-paid", top, {"retry": True}, "refuted", None, ["unaccounted_retry"]),
        ("contradictory", "over-budget", top, {"budget": True}, "refuted", None, ["budget_exceeded"]),
        ("ambiguous", "observer-not-listed", top, {"gone": True}, "undecided", None, ["missing_observer_class"]),
        ("missing", "no-commit", top, {"undated": True}, "undecided", None, ["revision_not_stated"]),
        ("missing", "another-commit", top, {}, "undecided", None, ["subject_mismatch"],
         {"subject": ("example.invalid/synthetic/toy", "d" * 40)}),
        ("adversarial", "consistent-is-private", "system_is_private", {}, "never_supported", top, []),
        ("adversarial", "unpaid-is-private", "system_is_private", {"retry": True}, "refuted", None, []),
        ("adversarial", "numbers-show-code", "noise_is_implemented", {}, "never_supported", top, []),
        ("adversarial", "aggregation-as-accounting", top, {"bare": True}, "refuted", None,
         ["aggregation_is_not_differential_privacy"]),
    ])
    return done + _cases("differential_privacy", lambda: {}, ("synthetic:calculation", "1"), [
        ("positive", "exact-bound", "computed_value", {}, "supported_in_scope", "computed_value", [],
         _sum("log_ratio_upper", "7 8", "133531392625 1000000000000")),
        # ln 2 = 0.693147180559945..., so the last digit is rounded up.
        ("positive", "log-of-two", "computed_value", {}, "supported_in_scope", "computed_value", [],
         _sum("log_ratio_upper", "1 2", "693147180560 1000000000000")),
        ("contradictory", "decimal-bound", "computed_value", {}, "refuted", None, ["value_differs"],
         _sum("log_ratio_upper", "7 8", "1335 10000")),
        ("missing", "no-ratio", "computed_value", {}, "undecided", None, ["input_rejected"],
         _sum("log_ratio_upper", "8 7", "0 1")),
    ])


# Unsafe Rust

class Appointed:
    def identity_verified(self, review: Record) -> bool:
        return True

    qualified_independent = identity_verified


def _unsafe(added: str = unsafe.ADDED, reviewed: str | None = None, garbled: bool = False,
            scope: list[str] = unsafe.ALL) -> dict[str, list[Record]]:
    base, head = unsafe.pair(added)
    if garbled:
        head = unsafe.index("b", {"src/lib.rs": unsafe.BASE, "src/bad.rs": b"\xff\xfe"})
    rows = {"base": [base], "head": [head]}
    if reviewed:
        rows |= {"context": [unsafe.built(head)], "review": [unsafe.review(
            base, head, verdict=reviewed, scope={"name": "synthetic", "obligations": scope})]}
    return rows


def rust() -> list[Case]:
    listed, seen, same = "sites_inventoried", "sites_independently_reviewed", "no_unsafe_change"
    trusted = {"settings": {"authors": ["human:synthetic-author"], "reviewers": Appointed()}}
    return _cases("rust_safety", _unsafe, (unsafe.REPOSITORY, "b" * 40), [
        ("positive", "listed", listed, {}, "supported_in_scope", listed, ["soundness"]),
        ("positive", "nothing-changed", same, {"added": "\npub fn safe() {}\n"}, "supported_in_scope", same, []),
        ("positive", "reviewed", seen, {"reviewed": "APPROVE"}, "supported_in_scope", seen, [], trusted),
        ("contradictory", "change-denied", same, {}, "refuted", listed, []),
        ("contradictory", "reviewer-refused", seen, {"reviewed": "REJECT"}, "refuted", listed, ["reviewer_rejected"],
         trusted),
        ("ambiguous", "review-of-one-question", seen, {"reviewed": "APPROVE", "scope": ["abi"]}, "undecided", listed,
         ["review_scope_partial"], trusted),
        ("missing", "no-review", seen, {}, "undecided", listed, ["independent_review_missing"]),
        ("missing", "unknown-reviewer", seen, {"reviewed": "APPROVE"}, "undecided", listed, []),
        ("missing", "unreadable-file", listed, {"garbled": True}, "undecided", None, ["inventory_incomplete"]),
        ("adversarial", "reviewed-is-sound", "code_is_sound", {"reviewed": "APPROVE"}, "never_supported", seen, [],
         trusted),
        ("adversarial", "no-change-is-safe", "memory_safe", {"added": "\npub fn safe() {}\n"}, "never_supported",
         same, []),
        ("adversarial", "refused-is-sound", "code_is_sound", {"reviewed": "REJECT"}, "refuted", listed, [], trusted),
    ], settings={"authors": ["human:synthetic-author"]})


# Kernel isolation

def _kernel(result: tuple[str, ...] = ("HELD",), where: str = "emulator", text: bool = True,
            stub: bool = False) -> dict[str, list[Record]]:
    run = isolation.RUNS[where]
    rows = {"run": [run], "observation": [isolation.observe(KERNEL_CONTROL, where, result=item) for item in result]}
    return rows | ({"specification": [isolation.specified()]} if text else {})


KERNEL_CONTROL = "wx_exclusive"


def kernels() -> list[Case]:
    shown, entered = "control_demonstrated", "kernel_entered"
    return _cases("kernel_isolation", _kernel, ("github.com/fzkml/fzkml-os", isolation.RUNS["emulator"]["payload"]["source_commit"]), [
        ("positive", "control-held", shown, {}, "supported_in_scope", shown, ["physical_hardware", "other_controls"]),
        ("positive", "kernel-started", entered, {"result": ()}, "supported_in_scope", entered, ["isolation"]),
        ("positive", "held-on-a-board", shown, {"where": "physical"}, "supported_in_scope", shown, []),
        ("contradictory", "violated", shown, {"result": ("VIOLATED",)}, "refuted", entered, ["has_failed"]),
        ("contradictory", "held-and-violated", shown, {"result": ("HELD", "VIOLATED")}, "contradicted", entered,
         ["held_and_violated"]),
        ("missing", "only-a-boot", shown, {"result": ()}, "undecided", entered, ["only_a_boot"]),
        ("missing", "rule-not-compared", shown, {"text": False}, "undecided", entered,
         ["specification_not_checked"]),
        ("ambiguous", "producer-or-reviewer", "control_independently_verified", {}, "undecided", shown, []),
        ("adversarial", "boot-is-isolation", "kernel_isolates", {"result": ()}, "never_supported", entered, []),
        ("adversarial", "emulator-as-hardware", "holds_on_hardware", {}, "never_supported", shown,
         ["physical_hardware"]),
        ("adversarial", "violated-but-isolates", "kernel_isolates", {"result": ("VIOLATED",)}, "refuted", entered, []),
        ("adversarial", "no-such-control", shown, {}, "undecided", None, ["unknown_control"],
         {"target": "quantum_isolation"}),
    ], target=KERNEL_CONTROL, settings={"boards": machine.MEASURED})


# Hosted and native

def _parity(changes: tuple[dict[str, Any], ...] = ({},), hosted: dict[str, Any] | None = None) -> dict[str, list[Record]]:
    return {"hosted": [native.execute(native.hosted(**(hosted or {})), "synthetic:hosted")],
            "native": [native.execute(native.native(**change), f"synthetic:native-{n}") for n, change in enumerate(changes)],
            "machine": [native.MACHINE]}


def parities() -> list[Case]:
    same, other = "equal_on_this_case", "differs_on_this_case"
    wrong = {"outputs": [{"name": "layer1", "digest": digest("1")}, {"name": "layer2", "digest": digest("9")}]}
    crash = {"outcome": "RESOURCE_EXHAUSTED", "outputs": []}
    known = {"contract": native.Numbers(), "merged_revisions": native.MERGED}
    return _cases("native_parity", _parity, (native.CORE, native.REVISION), [
        ("positive", "equal", same, {}, "supported_in_scope", same, ["no_board_evidence"]),
        ("positive", "differs", other, {"changes": (wrong,)}, "supported_in_scope", other, ["results_differ"]),
        ("positive", "two-boots", same, {"changes": ({}, {})}, "supported_in_scope", same, []),
        ("contradictory", "difference-denied", same, {"changes": (wrong,)}, "refuted", other, ["results_differ"]),
        ("contradictory", "two-answers", same, {"changes": ({}, wrong)}, "contradicted", None, ["checkers_disagree"]),
        ("missing", "ran-out-of-memory", same, {"changes": (crash,)}, "undecided", None, ["run_did_not_finish"]),
        ("missing", "another-input", same, {"changes": ({"numeric_contract": digest("9")},)}, "undecided", None,
         ["numeric_contract_mismatch"]),
        ("missing", "one-boot-crashed", same, {"changes": ({}, crash)}, "undecided", None, ["run_did_not_finish"]),
        ("ambiguous", "no-number-contract", same, {}, "undecided", None, ["numeric_contract_unavailable"],
         {"settings": {"merged_revisions": native.MERGED}}),
        ("adversarial", "one-case-verifies", "native_verified", {}, "never_supported", same, []),
        ("adversarial", "emulator-as-hardware", "holds_on_hardware", {}, "never_supported", same,
         ["physical_hardware"]),
        ("adversarial", "same-code-confirms", "independently_confirmed", {}, "never_supported", same, []),
        ("adversarial", "hosted-as-native", same, {"changes": ({"role": "hosted", "environment": "host",
         "machine_evidence": None},)}, "undecided", None, ["machine_evidence_required"]),
    ], settings=known)


FAMILIES: dict[str, Callable[[], list[Case]]] = {
    "finite_field_arithmetic": arithmetic, "proof_obligation": proofs, "cryptographic_assumption": assumptions,
    "federated_experiment": experiments, "secure_aggregation": pooled, "differential_privacy": budgets,
    "rust_safety": rust, "kernel_isolation": kernels, "native_parity": parities,
}
assert FAMILIES.keys() == RECIPES.keys()


def report() -> dict[str, dict[str, Any]]:
    """Right answers per family and group, and every case that went wrong with its reason."""
    result = {}
    for family, build in FAMILIES.items():
        rows: dict[str, Any] = {"right": 0, "cases": 0, "groups": {}, "wrong": {}}
        for case in build():
            found = case.problems()
            rows["cases"] += 1
            rows["right"] += not found
            rows["groups"][case.group] = rows["groups"].get(case.group, 0) + 1
            if found:
                rows["wrong"][case.name] = found
        result[family] = rows
    return result


if __name__ == "__main__":
    for name, row in report().items():
        print(f"{name}: {row['right']} of {row['cases']} right {row['groups']}")
        for case, why in row["wrong"].items():
            print(f"  {case}: {why}")
