"""Trace Core's specifications from a local clone. Reads Git objects only.

python -m spec_graph report --git DIR --commit OID [--since OID]
python -m spec_graph trace  --git DIR --commit OID SUBJECT
python -m spec_graph impact --git DIR --commit OID --since OID [--symbols]
"""

import argparse
import json

from fzkml_common import canonical, sha256
from repo_index import GitSource
from repo_index import build as build_index

from . import Graph, carry, changes, impact, symbols_at
from .core import load

REPOSITORY = "github.com/fzkml/fzkml"


def _line(graph: Graph, node_id: str) -> str:
    node = graph.nodes.get(node_id)
    if node is None:
        return f"{node_id} (gone)"
    cite = node["cite"]
    return f"{cite['path']}:{cite['start']}" if cite else node_id


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=("report", "trace", "impact"))
    parser.add_argument("subject", nargs="?")
    parser.add_argument("--git", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--since", help="keep the mappings established at this commit")
    parser.add_argument("--symbols", action="store_true", help="also name the code symbols and their users")
    arguments = parser.parse_args()
    graph = load(GitSource(REPOSITORY, arguments.git, arguments.commit))
    if arguments.command == "impact":
        if not arguments.since:
            parser.error("impact needs --since")
        report = impact(load(GitSource(REPOSITORY, arguments.git, arguments.since)), graph)
        if arguments.symbols:
            index = build_index(GitSource(REPOSITORY, arguments.git, arguments.commit))
            report["symbols"] = symbols_at(
                graph, index, [p["node"] for r in report["rules"] for p in r["places"]]
            )
        print(json.dumps(report, indent=2))
        return
    if arguments.since:
        old = load(GitSource(REPOSITORY, arguments.git, arguments.since))
        print(json.dumps(changes(old, graph), indent=2))
        graph = carry(old, graph)
    if arguments.command == "report":
        done = graph.traces()
        summary = {
            "graph": sha256(canonical(graph.payload)),
            "nodes": len(graph.nodes),
            "edges": len(graph.payload["edges"]),
            "linked": sum(item.status == "linked" for item in done),
            "traced": len(done),
            **graph.uncovered(),
        }
        print(json.dumps(summary, indent=2))
        return
    for item in graph.traces():
        if graph.nodes[item.node]["about"] == arguments.subject:
            print(f"{item.node}  {item.status}  {_line(graph, item.node)}")
            print(f"  {json.dumps(graph.nodes[item.node]['value'])}")
            for slot, status, nodes in item.slots:
                print(f"  {slot:15} {status:12} {', '.join(_line(graph, n) for n in nodes)}")
            for key, state in item.obligations:
                print(f"  obligation      {state:12} {key}")


if __name__ == "__main__":
    main()
