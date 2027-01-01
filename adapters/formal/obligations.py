"""What is still to be shown after a checker has answered, for one statement and for all of them."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, Record, parse_time, payload_digest, reference, seal, verify
from spec_graph import Graph

Payload = dict[str, Any]
PROPERTIES = (
    "constraint_soundness", "definition", "functional", "privacy", "range", "rounding", "security",
    "serialization", "side_channel",
)


def unresolved(statement: Payload, path: list[Payload], correspondence: str) -> list[Payload]:
    """Every step from the statement to a running program that no checker answer takes."""
    rows: list[tuple[str, str, str]] = []
    if correspondence != "review_cited":
        rows.append(("statement_describes_code", statement["target"]["path"], "A reviewed correspondence record."))
    else:
        rows.append(("review_counts", statement["target"]["path"], "Confirmation of the cited review by #6 and #24."))
    if statement["semantics"] != statement["target"]["semantics"]:
        change = f"{statement['semantics']}/{statement['target']['semantics']}"
        rows.append(("numbers_mean_the_same", change, "An argument that no value in the domain behaves differently."))
    # The theorem speaks about inputs that satisfy these. Whoever calls the code has to ensure it.
    for item in statement["domain"]:
        rows.append(("caller_respects_domain", item["variable"], "A check that refuses any other value before this code."))
    for number, item in enumerate(statement["hypotheses"], 1):
        rows.append(("caller_establishes_hypothesis", f"hypothesis-{number}", "The same check, or a theorem about the caller."))
        if item["witness"] is None:
            rows.append(("hypothesis_can_hold", f"hypothesis-{number}", "One value that satisfies it."))
    for item in path:
        if item["step"] == "obligation" and item["state"] in ("open", "stale"):
            rows.append(("specification_obligation", item["subject"], "Whatever the specification graph names for it."))
    for item in statement["unmodeled"]:
        rows.append(("not_modeled", item, "A separate statement about it."))
    rows.append(("artifact_matches_source", statement["target"]["path"], "A reproducible build, or a proof about the binary."))
    return [{"code": code, "subject": subject, "closed_by": how} for code, subject, how in sorted(set(rows))]


def portfolio(conclusions: list[Payload], graph: Graph) -> Payload:
    """What a set of conclusions says about each rule and file, and all that it leaves out.

    There is no total and no score. Many theorems about one file are still theorems about statements.
    """
    keys = [payload_digest(item) for item in conclusions]
    if len(set(keys)) != len(keys):
        raise ContractError("duplicate_id")
    refuted = {item["statement"] for item in conclusions if "statement_refuted" in item["problems"]}
    levels: dict[str, set[str]] = {}
    files: dict[str, dict[str, set[str]]] = {}
    for item in conclusions:
        if item["schema_version"] != "1.1.0":
            raise ContractError("conclusion_too_old")
        path = next(step["subject"] for step in item["path"] if step["step"] == "correspondence")
        held = files.setdefault(path, {"checked": set(), "searched": set(), "transfer": set(), "open": set()})
        level = item["level"]
        if item["statement"] in refuted:
            level = "none"
            held["open"].add("statement_refuted")
        else:
            if level == "checked_theorem":
                held["checked"].add(item["asked"])
            elif level == "bounded_search":
                held["searched"].add(item["asked"])
            if item["transfer"] != "blocked":
                held["transfer"].add(item["asked"])
        held["open"] |= {row["code"] for row in item["unresolved"]}
        for step in item["path"]:
            if step["step"] == "specification":
                # A conclusion about an older text of the rule says nothing about today's.
                levels.setdefault(step["subject"], set()).add("stale" if step["state"] == "stale" else level)
    order = ("checked_theorem", "bounded_search", "unchecked_suggestion", "stale", "none")
    rules = [
        {"node": key, "level": next((level for level in order if level in levels.get(key, ())), "none")}
        for key, node in sorted(graph.nodes.items())
        if node["standing"] == "normative" and node["value"]["type"] != "obligation"
    ]
    return {
        "schema_version": "1.0.0", "graph": payload_digest(graph.payload), "conclusions": sorted(keys),
        "rules": rules,
        "files": [
            {
                "path": path, "checked": sorted(held["checked"]), "searched": sorted(held["searched"] - held["checked"]),
                "awaiting_review": sorted(held["transfer"]),
                "nothing_known": sorted(set(PROPERTIES) - held["checked"] - held["searched"]),
                "open": sorted(held["open"]),
            }
            for path, held in sorted(files.items())
        ],
        "certifies": "nothing",
    }


def seal_portfolio(conclusions: list[Record], graph: Record, *, actor: dict[str, str], created_at: str) -> Record:
    """Always NO_DECISION."""
    if verify(graph)["envelope"]["kind"] != "spec_graph.graph" or any(
        verify(item)["envelope"]["kind"] != "formal.conclusion" for item in conclusions
    ):
        raise ContractError("wrong_kind")
    now = parse_time(created_at)
    if any(parse_time(item["envelope"]["created_at"]) > now for item in (graph, *conclusions)):
        raise ContractError("evidence_from_future")
    graph_ref = reference("graph", graph)
    for item in conclusions:
        if graph_ref not in item["envelope"]["inputs"]:
            raise ContractError("conclusion_for_another_graph")
    ordered = sorted(conclusions, key=lambda item: item["envelope"]["digest"])
    return seal(
        kind="formal.portfolio", subject_id=f"{graph['envelope']['subject']['id']}#formal",
        payload=portfolio([item["payload"] for item in conclusions], Graph(graph["payload"])),
        purpose="evidence", actor=actor, policy_epoch=graph["envelope"]["policy_epoch"], created_at=created_at,
        inputs=[graph_ref] + [reference(f"conclusion_{number}", item) for number, item in enumerate(ordered, 1)],
        outcome="NO_DECISION", reasons=["theorems_do_not_certify_code"],
        invalidated_by=["conclusion_changed", "specification_changed", "target_changed"],
    )
