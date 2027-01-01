"""Render a read-only operational dependency view over a verified programme report."""

import argparse
import sys
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, load, loads, sha256

HERE = Path(__file__).resolve().parent
_FIELDS = {"id", "needs", "issues", "decisions", "evidence"}


def dependency_order(stages: list[dict[str, Any]]) -> list[str]:
    graph = {}
    for stage in stages:
        if set(stage) != _FIELDS or any(type(stage[key]) is not list for key in ("needs", "issues", "decisions")):
            raise ContractError("invalid_operational_stage")
        name, parents = stage["id"], stage["needs"]
        if not isinstance(name, str) or not name or not all(isinstance(parent, str) for parent in parents):
            raise ContractError("invalid_operational_stage")
        if name in graph:
            raise ContractError("duplicate_operational_stage")
        if not isinstance(stage["evidence"], str) or not stage["evidence"] or not stage["issues"] or any(
            type(number) is not int or number < 1 for key in ("issues", "decisions") for number in stage[key]
        ):
            raise ContractError("invalid_operational_stage")
        graph[name] = tuple(sorted(set(parents)))
    if any(set(parents) - graph.keys() for parents in graph.values()):
        raise ContractError("unknown_operational_dependency")
    try:
        return list(TopologicalSorter(dict(sorted(graph.items()))).static_order())
    except CycleError:
        raise ContractError("cyclic_operational_dependency") from None


def view(report_bytes: bytes, graph_bytes: bytes, criteria_bytes: bytes, *, base: str) -> dict[str, Any]:
    report = load(report_bytes)
    if report["envelope"]["kind"] != "programme_status.report":
        raise ContractError("wrong_kind")
    data = report["payload"]
    if data["schema_version"] != "1.1.0":
        raise ContractError("unsupported_report_version")
    if data["base"]["commit"] != base:
        raise ContractError("stale_programme_report")
    if not data["coverage"]["complete"]:
        raise ContractError("incomplete_programme_report")
    graph = loads(graph_bytes)
    if not isinstance(graph, dict) or set(graph) != {"schema_version", "stages"} or graph["schema_version"] != "1.0.0":
        raise ContractError("invalid_operational_graph")
    stages = graph["stages"]
    if not isinstance(stages, list) or not stages or not all(isinstance(stage, dict) for stage in stages):
        raise ContractError("invalid_operational_graph")
    ordered = dependency_order(stages)
    by_issue = {row["issue"]: row for row in data["issues"]}
    decisions = {row["decision"]: row["state"] for row in data["decisions"]}
    by_stage = {stage["id"]: stage for stage in stages}
    views = []
    for name in ordered:
        stage = by_stage[name]
        if set(stage["issues"]) - by_issue.keys() or set(stage["decisions"]) - decisions.keys():
            raise ContractError("operational_input_missing")
        facts = []
        for number in stage["issues"]:
            row = by_issue[number]
            facts.append({key: row.get(key) for key in (
                "issue", "delivery", "implementation", "checks", "acceptance", "next_action",
            )})
        views.append({
            **stage, "issues": facts,
            "decisions": [{"decision": number, "reported_state": decisions[number]} for number in stage["decisions"]],
            "authorization": "NOT_VERIFIED",
        })

    criteria = loads(criteria_bytes)
    milestones = []
    for level in criteria["levels"]:
        if any(set(row["issues"]) - by_issue.keys() for row in level["requirements"]):
            raise ContractError("operational_input_missing")
        milestones.append({
            "level": level["level"], "name": level["name"], "requirements": level["requirements"],
            "criteria_blockers": level["blocked_by"],
            "reported_platform_levels": [
                row for row in data["levels"]
                if row["current"] and row["effective_level"] is not None and row["effective_level"] >= level["level"]
            ],
        })

    return {
        "schema_version": "1.0.0", "base": base, "captured_at": data["captured_at"],
        "programme_report": report["envelope"]["digest"], "graph": sha256(graph_bytes),
        "criteria": sha256(criteria_bytes), "stages": views, "milestones": milestones,
        "operational_authority": "NONE", "independent_acceptance": "NOT_OBTAINED",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--base", required=True, help="exact Model commit expected in the sealed report")
    args = parser.parse_args()
    try:
        body = view(args.report.read_bytes(), HERE.joinpath("operational.json").read_bytes(),
                    HERE.parents[1].joinpath("src/readiness/criteria.json").read_bytes(), base=args.base)
    except (ContractError, OSError) as error:
        print(f"REFUSED {error.code if isinstance(error, ContractError) else 'unreadable_file'}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(canonical(body) + b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
