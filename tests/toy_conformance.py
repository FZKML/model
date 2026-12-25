"""A synthetic copy of the contract's shape, so tests need no Core checkout."""

import json
import sys
from pathlib import Path

from support import digest

from repo_index import MemorySource
from spec_graph import Contract, build
from spec_graph import core

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

# Not the BN254 modulus: a small prime keeps the synthetic answers readable.
SPEC = """{
  "contract_version": "synthetic-1.0.0",
  "scale": 16,
  "input_encoding": "84 bytes; FZKNUM01; u16le features",
  "rounding": "round rational to nearest integer; exact half-way ties choose even integer",
  "clipping": "none; reject invalid inputs; no saturation or modular wrap",
  "field_modulus": "1000003"
}
"""
PROSE = "Public proof inputs are domain, w, interleaved (x_i,y_i,count_i), then output.\n"
IDENTITY = {"id": "synthetic:implementation", "language": "python", "revision": "r1", "digest": digest("a")}
CONFIGURATION = {"library_lock": digest("b"), "toolchain": "synthetic-1", "flags": ["--release"], "target": "synthetic"}


def graph(spec: str = SPEC, prose: str = PROSE):  # type: ignore[no-untyped-def]
    source = MemorySource("example.invalid/synthetic/core", {core.JSON: spec, core.PROSE: prose})
    rules = [rule for rule in core.RULES if rule.contract == core.NUM]
    return build(source, [Contract(core.NUM, core.JSON, r'"contract_version": "([^"]+)"')], rules)


def aggregation_text() -> bytes:
    """The sentences that the aggregation reading was written from, in a synthetic file."""
    from conformance.aggregation import _STATED

    stated = {key: f"synthetic; {text}." for key, text in _STATED.items()}
    return json.dumps({"version": "synthetic-aggregation", **stated}).encode()
