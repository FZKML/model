"""One finite property of the synthetic contract, with a mock receipt per tool.

No checker produced these outputs. They were typed by hand in the shapes the tools print.
"""

import sys
from pathlib import Path

from support import digest
from toy_spec import CONTRACT, OBLIGATIONS, rules, source

from fzkml_common import payload_digest, sha256
from spec_graph import Graph, build

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters"))

from formal import read
from formal.judge import TRUSTED

NAME = "halve_range"
TOOLS = {  # tool: checker, version, backend, transcript, assumptions declared by hand
    "lean": ("lean", "4.0.0-mock", None, f"'{NAME}' depends on axioms: [propext, Quot.sound]", None),
    "rocq": ("rocq", "9.0.0-mock", None, "Closed under the global context", None),
    "isabelle": ("isabelle", "2030-mock", None, "oracles:", ()),
    "verus": ("verus", "0.0.0-mock", "z3-4.0.0-mock", "verification results:: 1 verified, 0 errors", ()),
    "smt": ("z3", "4.0.0-mock", "z3-4.0.0-mock", "unsat", ()),
}
CURRENT = {"proof": digest("a"), "library_lock": digest("b")}


def graph(**changed: str) -> Graph:
    return build(source(**changed), [CONTRACT], rules(), OBLIGATIONS)


def target(found: Graph) -> str:
    return next(item["digest"] for item in found.payload["files"] if item["path"] == "host.rs")


def statement(tool: str, found: Graph | None = None) -> dict:
    found = found or graph()
    checker, version, backend, _, _ = TOOLS[tool]
    return {
        "schema_version": "1.0.0", "id": f"synthetic:{NAME}", "property": "range",
        "text": "For every n in [-8, 8], n/2 rounded to nearest, ties to even, lies in [-4, 4].",
        "formal_digest": digest("c"), "tool": tool,
        "semantics": "rust" if tool == "verus" else "mathematical_integers",
        "domain": [{"variable": "n", "low": -8, "high": 8, "node": "toy:spec/range"}],
        "hypotheses": [{"text": "-8 <= n and n <= 8", "witness": "n = 0"}],
        "allowed_assumptions": ["Quot.sound", "propext"],
        "allowed_checkers": [{"checker": checker, "version": version, "backend": backend}],
        "specification": {
            "repository": found.payload["source"]["repository"],
            "nodes": [
                {"node": key, "digest": found.digests[key]} for key in ("toy:spec/range", "toy:spec/rounding")
            ],
        },
        "target": {"path": "host.rs", "digest": target(found), "semantics": "rust"},
        "unmodeled": ["memory_safety", "privacy", "timing"],
    }


def receipt(tool: str, of: dict | None = None, text: str | None = None, declared: object = "default") -> dict:
    of = of or statement(tool)
    checker, version, backend, usual, by_hand = TOOLS[tool]
    text = usual if text is None else text
    found = read(tool, NAME, text, declared=by_hand if declared == "default" else declared)  # type: ignore[arg-type]
    smt = tool == "smt"
    return {
        "schema_version": "1.0.0", "mock": True, "statement": payload_digest(of),
        "formal_digest": of["formal_digest"], "proof": CURRENT["proof"],
        "toolchain": {
            "tool": tool, "checker": checker, "version": version, "backend": backend,
            "library_lock": CURRENT["library_lock"],
        },
        "target_digest": of["target"]["digest"] if tool == "verus" else None,
        "result": found.result,
        "scope": [{"variable": "n", "low": -8, "high": 8}] if smt else None,
        "negated_query": True if smt else None,
        "assumptions": [{"name": name, "kind": kind} for name, kind in found.assumptions],
        "assumptions_reported": found.complete, "names_statement": found.names_statement,
        "dependencies": [{"id": "mock-library/rounding", "digest": digest("d"), "state": "checked"}],
        "trusted_base": sorted(TRUSTED[tool]), "recheck": None, "output_digest": sha256(text.encode()),
    }


def exact(tool: str) -> tuple[dict, dict]:
    """Statement and receipt of version 1.1.0: the checker's bytes and every file it read."""
    item = statement(tool)
    item["schema_version"] = "1.1.0"
    item["allowed_checkers"][0]["executable"] = digest("f")
    found = receipt(tool, item)
    found["schema_version"] = "1.1.0"
    found["toolchain"] |= {"executable": digest("f"), "arguments": ["--synthetic", NAME]}
    named = {"statement": found["formal_digest"], "proof": found["proof"], "library_lock": CURRENT["library_lock"],
             "target": found["target_digest"], "configuration": digest("0")}
    found["inputs"] = [{"role": role, "name": f"synthetic/{role}", "digest": key} for role, key in named.items() if key]
    return item, found


def correspondence(of: dict, *, reviewer: str | None = None, decision: str = "accepted") -> dict:
    item = {
        "schema_version": "1.0.0", "statement": payload_digest(of), "target_digest": of["target"]["digest"],
        "specification": of["specification"]["nodes"], "method": "manual_mapping", "author": "synthetic:author",
        "mapping": [{"formal": "rne n 2", "code": "host.rs: ties_to_even(n, 2)"}],
        "semantic_differences": ["The code uses i64. The model uses unbounded integers."], "review": None,
    }
    if reviewer:
        item["review"] = {
            "record": digest("e"), "reviewer": reviewer, "decision": decision, "covers": payload_digest(item),
        }
    return item
