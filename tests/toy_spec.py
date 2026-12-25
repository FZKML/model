"""A synthetic one-formula contract with a reference, an implementation, constraints and a test."""

import re

from repo_index import MemorySource
from spec_graph import Contract, Obligation, Rule

REPO = "example.invalid/synthetic/toy"
FILES = {
    "spec.json": '{\n  "version": "toy-1.0.0",\n  "rounding": "ties to even",\n  "range": [-8, 8]\n}\n',
    "reference.py": "def halve(n):\n    return ties_to_even(n, 2)\n\nLOW, HIGH = -8, 8\n",
    "host.rs": "fn halve(n: i64) -> i64 { ties_to_even(n, 2) }\nconst RANGE: (i64, i64) = (-8, 8);\n",
    "circuit.rs": "fn constrain() { ties_to_even(); bound(-8, 8); }\n",
    "test.rs": "fn boundary() {\n    assert_eq!(halve(-3), -2);\n}\n",
}
_MODE = {"even": "nearest_ties_even", "up": "nearest_ties_up"}


def rounding(m: re.Match[str]) -> dict:
    return {"type": "rounding", "mode": _MODE[m[1]]}


def interval(m: re.Match[str]) -> dict:
    return {"type": "interval", "low": int(m[1]), "high": int(m[2]), "unit": "one", "stage": "input"}


def check(_: re.Match[str]) -> dict:
    return {"type": "check", "coverage": "sampled"}


def rules() -> list[Rule]:
    pair = r"(-?\d+), (-?\d+)"
    return [
        Rule("toy", "rounding", "spec", "spec.json", r'"ties to (\w+)"', rounding),
        Rule("toy", "range", "spec", "spec.json", rf'"range": \[{pair}\]', interval),
        Rule("toy", "rounding", "ref", "reference.py", r"ties_to_(\w+)", rounding, "reference"),
        Rule("toy", "range", "ref", "reference.py", rf"LOW, HIGH = {pair}", interval, "reference"),
        Rule("toy", "rounding", "host", "host.rs", r"ties_to_(\w+)", rounding, "implementation"),
        Rule("toy", "range", "host", "host.rs", rf"\({pair}\)", interval, "implementation"),
        Rule("toy", "rounding", "circuit", "circuit.rs", r"ties_to_(\w+)", rounding, "constraint"),
        Rule("toy", "range", "circuit", "circuit.rs", rf"bound\({pair}\)", interval, "constraint"),
        Rule("toy", "boundary", "test", "test.rs", r"^fn boundary.*?^\}", check, "test", covers=("rounding", "range")),
    ]


CONTRACT = Contract("toy", "spec.json", r'"version": "([^"]+)"')
OBLIGATIONS = [
    Obligation("toy", "total", "Every input in range has a result.", ("rounding", "range"), (("toy:test/boundary", "sampled_test"),)),
    Obligation("toy", "review", "Somebody independent has looked.", ("rounding",)),
]


def source(**changed: str) -> MemorySource:
    """``source(host_rs="…")`` replaces host.rs. An empty text removes the file."""
    files = dict(FILES)
    for key, text in changed.items():
        files[key.replace("_", ".")] = text
    return MemorySource(REPO, {path: text for path, text in files.items() if text})
