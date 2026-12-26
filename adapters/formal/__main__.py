"""Follow one finite property of Core's numeric contract to the place where the argument stops.

PYTHONPATH=src:adapters python -m formal --git DIR --commit OID

Reads Git objects only. No checker runs, so the result is an unchecked suggestion.
"""

import argparse
import json
from collections import Counter

from fzkml_common import payload_digest, sha256
from repo_index import GitSource
from spec_graph import Graph
from spec_graph.core import load

from . import judge, portfolio

NODES = ("fzknum:ledger/prediction.range", "fzknum:json/prediction", "fzknum:json/rounding", "fzknum:json/input")
CIRCUIT = "crates/fzkml-core/src/proof.rs"
# Written for readers. No checker has read it.
LEAN = """theorem prediction_range (w x : Int) (hw : -32 <= w /\\ w <= 32) (hx : -32 <= x /\\ x <= 32) :
    -64 <= rne (w * x) 16 /\\ rne (w * x) 16 <= 64
"""


def statement(graph: Graph, path: str, target: str) -> dict:
    span = {"low": -32, "high": 32, "node": "fzknum:json/input"}
    return {
        "schema_version": "1.0.0", "id": "fzknum/prediction_range", "property": "range",
        "text": "For all w and x in [-32, 32], RNE(w*x/16) lies in [-64, 64].",
        "formal_digest": sha256(LEAN.encode()), "tool": "lean", "semantics": "mathematical_integers",
        "domain": [{"variable": "w", **span}, {"variable": "x", **span}],
        "hypotheses": [], "allowed_assumptions": ["Classical.choice", "Quot.sound", "propext"],
        "allowed_checkers": [{"checker": "lean", "version": "unselected", "backend": None}],
        "specification": {
            "repository": graph.payload["source"]["repository"],
            "nodes": [{"node": key, "digest": graph.digests[key]} for key in NODES],
        },
        "target": {"path": path, "digest": target, "semantics": "r1cs"},
        "unmodeled": ["constraint_uniqueness", "field_wraparound", "privacy", "proof_system", "side_channels"],
    }


def not_run(item: dict) -> dict:
    nothing = sha256(b"")
    return {
        "schema_version": "1.0.0", "mock": True, "statement": payload_digest(item),
        "formal_digest": item["formal_digest"], "proof": nothing,
        "toolchain": {"tool": "lean", **item["allowed_checkers"][0], "library_lock": nothing},
        "target_digest": None, "result": "not_run", "scope": None, "negated_query": None,
        "assumptions": [], "assumptions_reported": False, "names_statement": False,
        "dependencies": [], "trusted_base": ["lean_kernel"], "recheck": None, "output_digest": nothing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--git", required=True)
    parser.add_argument("--commit", required=True)
    arguments = parser.parse_args()
    graph = load(GitSource("github.com/fzkml/fzkml", arguments.git, arguments.commit))
    files = {item["path"]: item["digest"] for item in graph.payload["files"]}
    item = statement(graph, CIRCUIT, files[CIRCUIT])
    receipt = not_run(item)
    result = judge(
        item, receipt, graph, proof=receipt["proof"], library_lock=sha256(b""), target=files[CIRCUIT]
    )
    print(item["text"])
    for step in result["path"]:
        print(f"  {step['step']:18} {step['state']:24} {step['subject']}")
    print(json.dumps({key: result[key] for key in ("level", "transfer", "first_gap", "problems", "gaps")}, indent=2))
    print("still to be shown:")
    for row in result["unresolved"]:
        print(f"  {row['code']:30} {row['subject']}")
    levels = Counter(row["level"] for row in portfolio([result], graph)["rules"])
    print("rules of the specification by best result:", dict(sorted(levels.items())))


if __name__ == "__main__":
    main()
