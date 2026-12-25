"""Builds suites: short ones checkable by hand, and Core's published vectors."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fzkml_common import ContractError, payload_digest, sha256
from spec_graph import Graph

from .reading import Outcome, rejected, value

HAND = "reader:hand"

# (numerator, divisor, answer, why). Every tie lies exactly between two integers.
_ROUND = [
    (8, 16, 0, "0.5 lies between 0 and 1. 0 is even."),
    (24, 16, 2, "1.5 lies between 1 and 2. 2 is even."),
    (-8, 16, 0, "-0.5 lies between -1 and 0. 0 is even."),
    (-24, 16, -2, "-1.5 lies between -2 and -1. -2 is even."),
    (-40, 16, -2, "-2.5 lies between -3 and -2. -2 is even."),
    (7, 16, 0, "Just below the tie."),
    (9, 16, 1, "Just above the tie."),
    (-7, 16, 0, "Just above the negative tie."),
    (-9, 16, -1, "Just below the negative tie."),
    (-6, 4, -2, "-1.5. Stated in the contract text."),
    (-2, 4, 0, "-0.5. Stated in the contract text."),
    (6, 4, 2, "1.5. Stated in the contract text."),
    (3072, 16, 192, "Largest numerator in the ledger. Exact."),
    (-3072, 16, -192, "Smallest numerator in the ledger. Exact."),
]
# w, then x, y, count per client. The answer lists predictions, gradients, updates, sum, weight, output.
_GOLDEN = ([8, 16, 16, 1, -8, -16, 2, 24, 8, 1], [8, -4, 12, -8, -6, 6, 10, 10, 6, 36, 4, 9])
_LARGEST = (
    [32, 32, -32, 4, 32, -32, 4, 32, -32, 4],
    # 32*32/16 = 64; (64+32)*32/16 = 192; 32 - 192/4 = -16; the mean of three equal values.
    [64, 64, 64, 192, 192, 192, -16, -16, -16, -192, 12, -16],
)


def wire(contract: dict[str, Any], numbers: list[int]) -> str:
    """Canonical bytes written out field by field, without range checks."""
    encoding = contract["encoding"]
    parts = [encoding["tag"].encode()]
    parts += [n.to_bytes(size, "little") for n, size in ((1, 2), (3, 2), (contract["scale"], 4))]
    parts.append(numbers[0].to_bytes(8, "little", signed=True))
    for at in range(1, len(numbers), 3):
        x, y, count = numbers[at : at + 3]
        parts += [x.to_bytes(8, "little", signed=True), y.to_bytes(8, "little", signed=True)]
        parts.append(count.to_bytes(4, "little"))
    return b"".join(parts).hex()


def _case(name: str, kind: str, operation: str, given: list[Any], expected: Outcome, supplier: str, why: str | None = None, mandatory: bool = True) -> dict[str, Any]:
    return {
        "id": name, "class": kind, "operation": operation, "input": [str(item) for item in given],
        "expected": [{"supplier": supplier, "outcome": expected}], "derivation": why,
        "mandatory": mandatory,
    }


def hand_suite(contract: dict[str, Any], revision: str = "1") -> dict[str, Any]:
    """Small cases that a reviewer can check with pencil and paper."""
    cases = [
        _case(f"round:{n}/{d}", "tie" if 2 * n % d == 0 and n % d else "boundary", "round", [n, d], value(answer), HAND, why)
        for n, d, answer, why in _ROUND
    ]
    cases.append(_case("round:zero-divisor", "malformed", "round", [1, 0], rejected(), HAND, "No value exists."))
    for name, kind, (numbers, trace) in (("golden", "golden", _GOLDEN), ("largest", "boundary", _LARGEST)):
        data = wire(contract, numbers)
        cases += [
            _case(f"evaluate:{name}", kind, "evaluate", [data], value(*trace), HAND, "Each step is one contract formula."),
            _case(f"encode:{name}", kind, "encode", numbers, value(data), HAND),
            _case(f"decode:{name}", kind, "decode", [data], value(*numbers), HAND),
        ]
    good = wire(contract, _GOLDEN[0])
    bad = {
        "trailing-byte": good + "00",
        "truncated": good[:-2],
        "unknown-tag": "00" + good[2:],
        "weight-33": wire(contract, [33, *_GOLDEN[0][1:]]),
        "weight-minus-33": wire(contract, [-33, *_GOLDEN[0][1:]]),
        "count-0": wire(contract, [*_GOLDEN[0][:-1], 0]),
        "count-5": wire(contract, [*_GOLDEN[0][:-1], 5]),
        "big-endian-weight": good[:32] + (8).to_bytes(8, "big").hex() + good[48:],
        "other-scale": wire({**contract, "scale": contract["scale"] * 2}, _GOLDEN[0]),
    }
    cases += [_case(f"decode:{name}", "malformed", "decode", [data], rejected(), HAND) for name, data in bad.items()]
    p = int(contract["field_modulus"])
    domain = int.from_bytes(bytes.fromhex(contract["digest"][7:])[:31], "little")
    inputs = [domain, 8, 16, 16, 1, p - 8, p - 16, 2, 24, 8, 1, 9]
    cases.append(_case("public:golden", "wrong_order", "public_inputs", [good], value(*inputs), HAND, "The order in the contract text. A negative z is written p-|z|."))
    cases.append(_case("verify:golden", "wrong_order", "verify", [good], value(*inputs), HAND, "A verifier must have been given exactly these inputs."))
    return {
        "schema_version": "1.0.0", "contract": contract,
        "suppliers": [{"id": HAND, "kind": "hand_calculation", "revision": revision, "digest": None}],
        "cases": cases,
        "limitations": ["Named cases only. Agreement says nothing about any other input."],
    }


_TRACE = ("predictions", "gradients", "updates")


def published_suite(contract: dict[str, Any], revision: str, read: Callable[[str], bytes]) -> dict[str, Any]:
    """Core's public vectors, written by its own reference. Read as data and never executed."""
    suppliers, cases = [], []
    for path in ("assets/public/numeric-v1.json", "assets/public/numeric-v1-edges.json"):
        raw = read(path)
        document = json.loads(raw)
        if "sha256:" + document["contract_sha256"] != contract["digest"]:
            raise ContractError("incompatible_contract")
        name = document["fixture_version"]
        suppliers.append({"id": f"core:{name}", "kind": "published_vector", "revision": revision, "digest": sha256(raw)})
        for index, item in enumerate(document["valid"]):
            want = item["expected"]
            trace = [n for key in _TRACE for n in want[key]]
            trace += [want["numerator"], want["denominator"], want["output"]]
            cases.append(_case(f"{name}:valid/{index}", "representative", "evaluate", [item["canonical_hex"]], value(*trace), f"core:{name}"))
        refused = document.get("invalid_hex") or [item["hex"] for item in document["invalid"]]
        for index, data in enumerate(refused):
            cases.append(_case(f"{name}:invalid/{index}", "malformed", "decode", [data], rejected(), f"core:{name}"))
    return {
        "schema_version": "1.0.0", "contract": contract, "suppliers": suppliers, "cases": cases,
        "limitations": ["Written by Core's reference implementation. Not an independent source of truth."],
    }


def contract_from_graph(graph: Graph, name: str = "fzknum") -> dict[str, Any]:
    """The contract as the specification graph (#14) read it. Missing or conflicting rules refuse."""

    def rule(about: str, kind: str) -> dict[str, Any]:
        found = [
            node["value"]
            for node in graph.nodes.values()
            if (node["contract"], node["about"], node["standing"]) == (name, about, "normative")
            and node["value"]["type"] == kind
        ]
        if not found or any(item != found[0] for item in found):
            raise ContractError("incompatible_contract", about)
        return {key: item for key, item in found[0].items() if key != "type"}

    head = graph.contracts.get(name)
    if head is None:
        raise ContractError("incompatible_contract", "contract")
    return {
        "id": name, "version": head["version"], "digest": head["digest"],
        "scale": rule("scale", "scale")["denominator"],
        "rounding": rule("rounding", "rounding")["mode"],
        "overflow": rule("overflow", "overflow")["policy"],
        "encoding": rule("wire", "serialization"),
        "field_modulus": str(rule("field.modulus", "parameter")["value"]),
        "public_inputs": rule("public_input_order", "parameter")["value"].split(","),
    }


def answer(suite: dict[str, Any], implementation: Callable[[str, list[str]], Outcome], *, identity: dict[str, str], configuration: dict[str, Any]) -> dict[str, Any]:
    """Ask an implementation every question except proof verification, which is never run here."""
    return {
        "schema_version": "1.0.0", "suite": payload_digest(suite), "contract": suite["contract"],
        "implementation": identity, "configuration": configuration,
        "observations": [
            {"case": case["id"], "outcome": implementation(case["operation"], case["input"])}
            for case in suite["cases"]
            if case["operation"] != "verify"
        ],
        "receipts": [], "relation": None, "key": None,
    }
