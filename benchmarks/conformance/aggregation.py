"""The protected aggregation contract: a reading in plain integers, and its cases.

Covers what happens between accepted updates and a released model: sharing, reconstruction, decoding of
the offset sum, the range checks and the final rounding. Written from the published text. Core states a
digest of each full table, so agreement on a table covers every row of it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from functools import cache
from itertools import product
from typing import Any

from fzkml_common import ContractError, sha256

from .reading import Outcome, _Refused, nearest_even, rejected, value
from .suite import HAND, _case

SPEC = "specs/aggregation-v2.json"
SENSITIVITY = "specs/privacy/sensitivity-pilot-a1-v1.json"
SUBGROUP = 2736030358979909402780800718157159386076813972158567259200215660948447373041
"""Order of the prime subgroup of BabyJubJub. The contract names the field and not its size."""
OFFSET, INPUT, WEIGHT = 80, 32, 4
_STATED = {
    "numeric_relation": "scale 16, ties-to-even, input range [-32,32], local output [-80,80]",
    "sharing_encoding": "u=local_update+80 in BabyJubJub scalar field; weighted sum decoded without wrap,"
    " subtract 80*denominator, then ties-to-even division",
    "context": "weights in [1,4]",
    "construction": "degree-one Shamir",
    "parent_range": "a child whose model is outside [-32,32] is never released",
}


def aggregation_contract(raw: bytes) -> dict[str, Any]:
    """Refuses a text that no longer states the rules this file was written from."""
    spec = json.loads(raw)
    for field, words in _STATED.items():
        if words not in spec.get(field, ""):
            raise ContractError("incompatible_contract", field)
    return {
        "id": "protected-aggregation", "version": spec["version"], "digest": sha256(raw),
        "scale": 16, "rounding": "nearest_ties_even", "overflow": "reject",
        "encoding": {"length": 32, "tag": "dense-rne-offset80-v1", "byte_order": "little"},
        "field_modulus": str(SUBGROUP), "public_inputs": [],
    }


@cache
def local_update(w: int, x: int, y: int) -> int:
    if any(abs(item) > INPUT for item in (w, x, y)):
        raise _Refused
    return w - nearest_even(nearest_even((nearest_even(w * x, 16) - y) * x, 16), 4)


def _weights(weights: list[int]) -> int:
    if len(weights) != 3 or any(not 1 <= item <= WEIGHT for item in weights):
        raise _Refused
    return sum(weights)


def decode_sum(weights: list[int], encoded: int) -> tuple[int, int, int]:
    """Any field element above the largest honest sum is refused, so a wrapped sum is too."""
    total = _weights(weights)
    if not 0 <= encoded <= 2 * OFFSET * total:
        raise _Refused
    return encoded - OFFSET * total, total, nearest_even(encoded - OFFSET * total, total)


def reconstruct(i: int, left: int, j: int, right: int) -> int:
    """The value at 0 of the line through two shares, which lie at 1, 2 or 3."""
    if i == j or not {i, j} <= {1, 2, 3} or any(not 0 <= s < SUBGROUP for s in (left, right)):
        raise _Refused
    return (left * j - right * i) * pow(j - i, -1, SUBGROUP) % SUBGROUP


def release(w: int, weights: list[int], records: list[int]) -> tuple[int, int, int]:
    if len(records) != 6:
        raise _Refused
    updates = [local_update(w, records[k], records[k + 1]) for k in (0, 2, 4)]
    encoded = sum(c * (u + OFFSET) for c, u in zip(weights, updates, strict=True))
    found = decode_sum(weights, encoded)
    if abs(found[2]) > INPUT:
        raise _Refused  # The next round could not start from this model.
    return found


def _rows(name: str) -> Iterator[tuple[int, ...]]:
    span = range(-INPUT, INPUT + 1)
    if name == "local_update":
        yield from ((w, x, y, local_update(w, x, y)) for w, x, y in product(span, span, span))
    elif name == "round":
        yield from ((n, d, nearest_even(n, d)) for d in range(1, 17) for n in range(-80 * d, 80 * d + 1))
    elif name == "decode_sum":
        for weights in product(range(1, WEIGHT + 1), repeat=3):
            for encoded in range(2 * OFFSET * sum(weights) + 1):
                yield (*weights, encoded, *decode_sum(list(weights), encoded))
    else:
        raise ContractError("unknown_table")


@cache
def table(name: str) -> str:
    done = hashlib.sha256()
    for row in _rows(name):
        done.update((",".join(map(str, row)) + "\n").encode())
    return done.hexdigest()


@cache
def largest_change() -> tuple[int, int]:
    """(weighted sum, model): the most that replacing one client's record can move them.

    Tries every parent, weight vector, client, and sum the other two can reach. A larger update never
    gives a smaller output, so the two extreme updates of the replaced client suffice.
    """
    span, most, moved = range(-INPUT, INPUT + 1), 0, 0
    for w in span:
        reach = {local_update(w, x, y) for x, y in product(span, span)}
        low, high = min(reach), max(reach)
        for a, b in product(range(1, WEIGHT + 1), repeat=2):
            if a > b:
                continue  # The other two clients are interchangeable.
            others = {a * u + b * v for u, v in product(reach, reach)}
            for c in range(1, WEIGHT + 1):
                total = a + b + c
                most = max(most, c * (high - low))
                moved = max(
                    moved,
                    *(nearest_even(c * high + rest, total) - nearest_even(c * low + rest, total) for rest in others),
                )
    return most, moved


class AggregationReading:
    id = "model:integer-reading"

    def __call__(self, operation: str, given: list[str]) -> Outcome:
        try:
            if operation == "table":
                return value(table(given[0]))
            numbers = [int(item) for item in given]
            if operation == "local_update":
                return value(local_update(*numbers))
            if operation == "decode_sum":
                return value(*decode_sum(numbers[:3], *numbers[3:]))
            if operation == "reconstruct":
                return value(reconstruct(*numbers))
            if operation == "release":
                return value(*release(numbers[0], numbers[1:4], numbers[4:]))
            if operation == "largest_change":
                return value(*largest_change())
        except (_Refused, TypeError, ValueError):
            return rejected()
        raise ContractError("unknown_operation")


_Q = SUBGROUP
_DECODE = [
    ("largest", "boundary", 640, (320, 4, 80), "Every update is 80: 640 - 4*80 = 320, and 320/4 = 80."),
    ("smallest", "boundary", 0, (-320, 4, -80), "Every update is -80."),
    ("tie-down", "tie", 322, (2, 4, 0), "2/4 lies between 0 and 1. 0 is even."),
    ("tie-up", "tie", 326, (6, 4, 2), "6/4 lies between 1 and 2. 2 is even."),
    ("negative-tie-up", "tie", 318, (-2, 4, 0), "-2/4 lies between -1 and 0. 0 is even."),
    ("negative-tie-down", "tie", 314, (-6, 4, -2), "-6/4 lies between -2 and -1. -2 is even."),
    ("one-too-large", "overflow", 641, None, "More than 160 for each unit of weight."),
    ("wrapped-below-zero", "overflow", _Q - 1, None, "-1 in the field. It must not be read as a large sum."),
    ("low-64-bits-look-valid", "overflow", 2**64 + 322, None, "Cut to 64 bits this would be 322."),
]
_SHARES = [
    ("line", "representative", (1, 8, 2, 11), 5, "5 + 3t is 8 at 1 and 11 at 2."),
    ("line-13", "representative", (1, 8, 3, 14), 5, "The same line at 1 and 3."),
    ("order", "wrong_order", (2, 11, 1, 8), 5, "The order of the shares does not matter."),
    ("wrapped-slope", "overflow", (1, _Q - 1, 2, _Q - 7), 5, "5 - 6t is -1 at 1 and -7 at 2."),
    ("same-recipient", "malformed", (1, 8, 1, 8), None, "One share twice is one share."),
    ("no-such-recipient", "malformed", (1, 8, 4, 17), None, "Recipients are 1, 2 and 3."),
    ("zero-point", "malformed", (0, 5, 1, 8), None, "The point 0 is the secret itself."),
    ("unreduced", "malformed", (1, _Q + 8, 2, 11), None, "A second spelling of the same share."),
]


def aggregation_suite(contract: dict[str, Any], revision: str = "1") -> dict[str, Any]:
    """Cases that a reviewer can check with pencil and paper."""

    def outcome(answer: Any) -> Outcome:
        if answer is None:
            return rejected()
        return value(*(answer if isinstance(answer, tuple) else (answer,)))

    cases = [
        _case(f"decode_sum:{name}", kind, "decode_sum", [1, 2, 1, given], outcome(want), HAND, why)
        for name, kind, given, want, why in _DECODE
    ]
    cases += [
        _case(f"decode_sum:weight-{bad}", "malformed", "decode_sum", [1, bad, 1, 0], rejected(), HAND, "Weights are 1 to 4.")
        for bad in (0, 5, -1)
    ]
    cases += [
        _case(f"reconstruct:{name}", kind, "reconstruct", list(given), outcome(want), HAND, why)
        for name, kind, given, want, why in _SHARES
    ]
    cases += [
        _case("local_update:largest-step", "boundary", "local_update", [32, 32, -32], value(-16), HAND,
              "32*32/16 = 64; (64+32)*32/16 = 192; 32 - 192/4 = -16."),
        _case("local_update:outside", "malformed", "local_update", [32, 33, 0], rejected(), HAND, "Inputs end at 32."),
        _case("release:golden", "golden", "release", [8, 1, 2, 1, 16, 16, -8, -16, 24, 8], value(36, 4, 9), HAND,
              "Updates 10, 10 and 6 as in the fzknum golden case. 10 + 20 + 6 = 36, and 36/4 = 9."),
        _case("release:outside-parent-range", "boundary", "release", [-32, 1, 1, 1, *[-12, 32] * 3], rejected(), HAND,
              "-32*-12/16 = 24; (24-32)*-12/16 = 6; 6/4 rounds to 2; each update is -34, and so is the mean."),
    ]
    return _suite(contract, [{"id": HAND, "kind": "hand_calculation", "revision": revision, "digest": None}], cases,
                  "Named cases only. Agreement says nothing about any other input.")


def _suite(contract: dict[str, Any], suppliers: list[Any], cases: list[Any], limit: str) -> dict[str, Any]:
    return {"schema_version": "1.1.0", "contract": contract, "suppliers": suppliers, "cases": cases, "limitations": [limit]}


def published_aggregation_suite(
    contract: dict[str, Any], revision: str, read: Callable[[str], bytes]
) -> dict[str, Any]:
    """Core's stated rounds, table digests and largest changes. Read as data and never executed."""
    raw = read(SENSITIVITY)
    record = json.loads(raw)
    name = f"core:{record['version']}"
    stated, results = record["released_function"], record["results"]
    cases = [
        _case(f"table:{key}", "exhaustive", "table", [key], value(stated[field]), name)
        for key, field in (
            ("local_update", "local_update_table_sha256"), ("round", "round_even_table_sha256"),
            ("decode_sum", "decode_table_sha256"),
        )
    ]
    for index, item in enumerate(record["runtime_rounds"]):
        given = [item["parent"], *item["weights"], *(n for row in item["records"] for n in row)]
        done = item["status"] == "released"
        want = value(item["weighted_sum"], item["denominator"], item["model"]) if done else rejected()
        cases.append(_case(f"round:{index}", "representative" if done else "boundary", "release", given, want, name))
    cases.append(_case("largest-change", "exhaustive", "largest_change", [], value(
        results["max_weighted_sum_sensitivity"]["weighted_sum"], results["max_model_sensitivity"]["model"]), name))
    return _suite(contract, [{"id": name, "kind": "published_vector", "revision": revision, "digest": sha256(raw)}], cases,
                  "Written by Core's reference implementation. Not an independent source of truth.")
