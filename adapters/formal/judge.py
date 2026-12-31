"""Decide what one receipt supports for one statement, and where the way to the code stops."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, Record, parse_time, payload_digest, reference, seal, validate, verify
from spec_graph import Graph

from .obligations import unresolved

Payload = dict[str, Any]

# Parts nobody can leave out of the trusted base of each tool.
TRUSTED = {
    "lean": {"lean_kernel"},
    "rocq": {"rocq_kernel"},
    "isabelle": {"isabelle_kernel"},
    "verus": {"rust_semantics_model", "smt_solver", "verus_vcgen"},
    "smt": {"query_encoding", "smt_solver"},
}
KERNEL = ("lean", "rocq", "isabelle")
_UNFINISHED = {
    "refuted": "statement_refuted", "failed": "proof_failed", "timeout": "checker_timeout",
    "unknown": "solver_unknown", "error": "output_not_understood", "not_run": "not_checked",
}


def _contains(outer: Payload, low: int, high: int) -> bool:
    return bool(outer["low"] <= low and high <= outer["high"])


def _validate(value: Payload, name: str) -> None:
    version = value.get("schema_version") if isinstance(value, dict) else "1.0.0"
    if version not in ("1.0.0", "1.1.0"):
        raise ContractError("unknown_schema")
    validate(value, f"formal/{name}-{version}.json")


def _check_statement(statement: Payload) -> None:
    _validate(statement, "statement")
    names = [item["variable"] for item in statement["domain"]]
    if len(set(names)) != len(names):
        raise ContractError("duplicate_id")
    if any(item["low"] > item["high"] for item in statement["domain"]):
        raise ContractError("empty_domain", "a statement about no values is vacuous")


def _checker(statement: Payload, receipt: Payload, proof: str, library_lock: str) -> set[str]:
    """Why the receipt does not support the statement. Empty means that it does."""
    chain, result, tool = receipt["toolchain"], receipt["result"], receipt["toolchain"]["tool"]
    found: set[str] = set()

    def when(condition: bool, code: str) -> None:
        if condition:
            found.add(code)

    when(receipt["statement"] != payload_digest(statement), "statement_mismatch")
    when(receipt["formal_digest"] != statement["formal_digest"], "statement_mismatch")
    when(tool != statement["tool"], "unapproved_checker")
    when(receipt["proof"] != proof, "proof_changed")
    when(chain["library_lock"] != library_lock, "library_changed")
    # The statement decides how exactly a checker is named. An older receipt cannot meet a stricter one.
    when(
        not any(all(chain.get(key) == want for key, want in item.items()) for item in statement["allowed_checkers"]),
        "unapproved_checker",
    )
    found |= _inputs(receipt)
    when(result in _UNFINISHED, _UNFINISHED.get(result, ""))
    # Only an SMT solver searches; the others claim a proof.
    when((tool == "smt") == (result == "proved"), "result_does_not_fit_tool")
    when(tool != "smt" and result == "no_counterexample", "result_does_not_fit_tool")
    if result == "not_run":
        found.discard("result_does_not_fit_tool")
    when(any(item["kind"] == "admitted" for item in receipt["assumptions"]), "admitted_lemma")
    when(
        any(
            item["kind"] != "admitted" and item["name"] not in statement["allowed_assumptions"]
            for item in receipt["assumptions"]
        ),
        "unsupported_assumption",
    )
    when(not receipt["assumptions_reported"], "assumptions_not_reported")
    states = {item["state"] for item in receipt["dependencies"]}
    when("admitted" in states, "admitted_lemma")
    when("unchecked" in states, "unchecked_dependency")
    needed = set(TRUSTED[tool])
    if any(item["kind"] == "native_evaluation" for item in receipt["assumptions"]):
        needed.add("compiler")
    when(not needed <= set(receipt["trusted_base"]), "trusted_base_incomplete")
    when(tool in ("verus", "smt") and chain["backend"] is None, "trusted_base_incomplete")
    when(receipt["recheck"] is not None and not receipt["recheck"]["accepted"], "recheck_rejected")
    if tool == "smt":
        when(receipt["negated_query"] is not True, "query_not_negated")
        search = receipt["scope"]
        when(search is None, "search_scope_missing")
        if search is not None:
            names = {bound["variable"] for bound in search}
            domain = {bound["variable"] for bound in statement["domain"]}
            when(len(names) != len(search) or any(row["low"] > row["high"] for row in search),
                 "invalid_search_scope")
            when(not names <= domain, "unknown_search_variable")
    else:
        when(receipt["scope"] is not None or receipt["negated_query"] is not None, "result_does_not_fit_tool")
    if result == "refuted" and (found != {"statement_refuted"} or not _within(statement, receipt)):
        # A counterexample to another question, or from outside the domain, refutes nothing.
        found.discard("statement_refuted")
        found.add("counterexample_not_usable")
    return found


def _inputs(receipt: Payload) -> set[str]:
    """The files the checker read are the ones the receipt speaks about."""
    if "inputs" not in receipt:
        return set()
    read: dict[str, set[str]] = {}
    for item in receipt["inputs"]:
        read.setdefault(item["role"], set()).add(item["digest"])
    named = {
        "statement": receipt["formal_digest"], "proof": receipt["proof"],
        "library_lock": receipt["toolchain"]["library_lock"], "target": receipt["target_digest"],
    }
    found = set()
    for role, digest in named.items():
        if role not in read and digest is not None:
            found.add("input_not_recorded")
        elif role in read and read[role] != {digest}:
            found.add("input_mismatch")
    return found


def _within(statement: Payload, receipt: Payload) -> bool:
    """Whether everything searched lies inside the domain of the statement."""
    domain = {item["variable"]: item for item in statement["domain"]}
    searched = {item["variable"]: item for item in receipt["scope"] or ()}
    return bool(domain) and domain.keys() == searched.keys() and all(
        _contains(domain[name], item["low"], item["high"]) for name, item in searched.items()
    )


def _covers(statement: Payload, receipt: Payload) -> bool:
    """Whether a bounded search covered the whole domain of the statement."""
    if receipt["scope"] is None:
        return True
    searched = {item["variable"]: item for item in receipt["scope"]}
    return bool(statement["domain"]) and all(
        item["variable"] in searched and _contains(searched[item["variable"]], item["low"], item["high"])
        for item in statement["domain"]
    )


def _correspondence(statement: Payload, item: Payload | None, target: str | None) -> tuple[str, set[str]]:
    if item is None:
        return "none", {"no_correspondence"}
    validate(item, "formal/correspondence-1.0.0.json")
    current = (payload_digest(statement), target, statement["specification"]["nodes"])
    if (item["statement"], item["target_digest"], item["specification"]) != current:
        return "stale", {"correspondence_stale"}
    review = item["review"]
    if review is None:
        return "claimed", {"correspondence_not_reviewed"}
    if review["covers"] != payload_digest({**item, "review": None}):
        return "stale", {"correspondence_review_stale"}
    if review["reviewer"] == item["author"]:
        return "claimed", {"self_review"}
    if review["decision"] == "rejected":
        return "rejected", {"correspondence_rejected"}
    return "review_cited", set()


def judge(
    statement: Payload,
    receipt: Payload,
    graph: Graph,
    *,
    proof: str,
    library_lock: str,
    target: str | None,
    correspondence: Payload | None = None,
    asked: str | None = None,
) -> Payload:
    """The payload of a ``formal.conclusion``.

    ``proof``, ``library_lock`` and ``target`` are the digests of today's bytes, not of the receipt's.
    ``asked`` is the property the reader wants. It defaults to the one the statement is about.
    """
    _check_statement(statement)
    _validate(receipt, "receipt")
    asked = asked or statement["property"]
    problems = _checker(statement, receipt, proof, library_lock)
    gaps = {f"unmodeled_{item}"[:64] for item in statement["unmodeled"]}

    if receipt["result"] == "not_run" and "statement_mismatch" not in problems:
        level, basis = "unchecked_suggestion", "none"
    elif problems:
        level, basis = "none", "none"
    else:
        tool = receipt["toolchain"]["tool"]
        level = "bounded_search" if tool == "smt" else "checked_theorem"
        basis = "kernel" if tool in KERNEL else "solver"
    if not problems and not _covers(statement, receipt):
        gaps.add("search_smaller_than_statement")
    if "inputs" not in receipt:
        gaps |= {"checker_build_not_recorded", "inputs_not_recorded"}
    if not receipt["names_statement"]:
        gaps.add("output_does_not_name_statement")
    if any(item["witness"] is None for item in statement["hypotheses"]):
        gaps.add("possibly_vacuous")

    # From here on: does it say anything about the code?
    blocked: set[str] = set()
    if asked != statement["property"]:
        blocked.add("property_not_modeled")
    if graph.payload["source"]["repository"] != statement["specification"]["repository"]:
        blocked.add("wrong_repository")
    if target is None or target != statement["target"]["digest"]:
        blocked.add("target_changed")
    if receipt["target_digest"] not in (None, statement["target"]["digest"]):
        blocked.add("target_mismatch")
    if statement["semantics"] != statement["target"]["semantics"]:
        gaps.add("semantics_differ")

    path: list[Payload] = [
        {"step": "statement", "subject": statement["id"], "state": "stated"},
        {"step": "checker", "subject": receipt["toolchain"]["checker"], "state": level},
    ]
    for item in statement["specification"]["nodes"]:
        key = item["node"]
        if graph.digests.get(key) != item["digest"]:
            blocked.add("specification_changed")
            path.append({"step": "specification", "subject": key, "state": "stale"})
            continue
        trace = graph.trace(key)
        path.append({"step": "specification", "subject": key, "state": trace.status})
        for slot, state, _ in trace.slots:
            path.append({"step": slot, "subject": key, "state": state})
            if state != "linked":
                gaps.add(f"{slot}_{state}")
        for name, state in trace.obligations:
            path.append({"step": "obligation", "subject": name, "state": state})
            if state in ("open", "stale"):
                gaps.add(f"obligation_{state}")
        if trace.status in ("contradicted", "stale"):
            blocked.add(f"specification_{trace.status}")
    if not statement["domain"]:
        gaps.add("domain_not_linked")
    for item in statement["domain"]:
        if item["node"] is None:
            gaps.add("domain_not_linked")
            continue
        node = graph.nodes.get(item["node"])
        if node is None or node["value"]["type"] != "interval":
            blocked.add("domain_not_specified")
        elif not _contains(item, node["value"]["low"], node["value"]["high"]):
            blocked.add("domain_smaller_than_specification")

    state, reasons = _correspondence(statement, correspondence, target)
    blocked |= reasons
    if correspondence and correspondence["semantic_differences"]:
        gaps.add("semantic_differences_listed")
    path.append({"step": "correspondence", "subject": statement["target"]["path"], "state": state})
    path.append({"step": "compiled_artifact", "subject": statement["target"]["path"], "state": "not_modeled"})
    gaps.add("compiled_artifact_not_modeled")

    # Where a careful reader has to stop. The compiled artifact is always such a place.
    sound = {
        "stated", "bounded_search", "checked_theorem", "linked", "review_cited",
        "exhaustive_test_present", "sampled_test_present", "argument_present",
    }
    first = next(item["step"] for item in path if item["state"] not in sound)
    everything = problems | blocked
    return {
        "schema_version": "1.1.0",
        "statement": payload_digest(statement),
        "receipt": payload_digest(receipt),
        "correspondence": payload_digest(correspondence) if correspondence else None,
        "asked": asked,
        "level": level,
        "basis": basis,
        "correspondence_state": state,
        "transfer": "blocked"
        if everything or level != "checked_theorem"
        else "awaiting_review_confirmation",
        "assumptions": receipt["assumptions"],
        "trusted_base": receipt["trusted_base"],
        "path": path,
        "first_gap": first,
        "problems": sorted(everything),
        "gaps": sorted(gaps),
        "unresolved": unresolved(statement, path, state),
        "certifies_implementation": False,
    }


def seal_conclusion(
    statement: Record,
    receipt: Record,
    graph: Record,
    *,
    actor: dict[str, str],
    created_at: str,
    correspondence: Record | None = None,
    **current: Any,
) -> Record:
    """FAIL if the statement was refuted, otherwise NO_DECISION. Nothing here accepts anything."""
    records = [statement, receipt, graph]
    required = ["formal.statement", "formal.receipt", "spec_graph.graph"]
    if correspondence is not None:
        records.append(correspondence)
        required.append("formal.correspondence")
    if [verify(item)["envelope"]["kind"] for item in records] != required:
        raise ContractError("wrong_kind")
    now = parse_time(created_at)
    if any(parse_time(item["envelope"]["created_at"]) > now for item in records):
        raise ContractError("evidence_from_future")
    payload = judge(
        statement["payload"], receipt["payload"], Graph(graph["payload"]),
        correspondence=correspondence["payload"] if correspondence is not None else None, **current,
    )
    inputs = [reference("statement", statement), reference("receipt", receipt), reference("graph", graph)]
    if correspondence is not None:
        inputs.append(reference("correspondence", correspondence))
    return seal(
        kind="formal.conclusion",
        subject_id=f"{statement['envelope']['subject']['id']}#conclusion",
        payload=payload,
        purpose="evidence",
        actor=actor,
        policy_epoch=statement["envelope"]["policy_epoch"],
        created_at=created_at,
        inputs=inputs,
        outcome="FAIL" if "statement_refuted" in payload["problems"] else "NO_DECISION",
        reasons=sorted({f"level_{payload['level']}", f"transfer_{payload['transfer']}", *payload["problems"]}),
        invalidated_by=sorted(
            ["checker_changed", "input_changed", "library_changed", "proof_changed", "specification_changed", "target_changed"]
        ),
    )
