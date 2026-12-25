"""A second reading of the fzknum contract, in plain integers.

Core's reference uses rational arithmetic and its host code uses Euclidean division. This one
compares doubled distances instead, so the three do not share a method. It was written from the
published text, not from their code. It is not a product implementation and proves nothing.
"""

from __future__ import annotations

import struct
from typing import Any

from fzkml_common import ContractError

Outcome = dict[str, Any]
_ROW = struct.Struct("<qqI")


def rejected() -> Outcome:
    return {"state": "rejected", "value": []}


def value(*items: int | str) -> Outcome:
    return {"state": "value", "value": [str(item) for item in items]}


class _Refused(Exception):
    pass


def nearest_even(n: int, d: int) -> int:
    """The integer closest to n/d. At equal distance, the even one."""
    if d <= 0:
        raise _Refused
    low = n // d
    below, above = 2 * (n - low * d), 2 * ((low + 1) * d - n)
    if below != above:
        return low if below < above else low + 1
    return low if low % 2 == 0 else low + 1


class Reading:
    """Answers suite questions for one contract payload."""

    id = "model:integer-reading"

    def __init__(self, contract: dict[str, Any], domain: int | None = None) -> None:
        if contract["rounding"] != "nearest_ties_even" or contract["overflow"] != "reject":
            raise ContractError("incompatible_contract")
        self.scale: int = contract["scale"]
        self.length: int = contract["encoding"]["length"]
        self.tag: bytes = contract["encoding"]["tag"].encode()
        self.modulus = int(contract["field_modulus"])
        self.domain = domain if domain is not None else self._domain(contract["digest"])

    @staticmethod
    def _domain(digest: str) -> int:
        return int.from_bytes(bytes.fromhex(digest.removeprefix("sha256:"))[:31], "little")

    def _header(self) -> bytes:
        return self.tag + struct.pack("<HHI", 1, 3, self.scale)

    def _check(self, w: int, rows: list[tuple[int, int, int]]) -> None:
        if len(rows) != 3 or not -32 <= w <= 32:
            raise _Refused
        for x, y, count in rows:
            if not (-32 <= x <= 32 and -32 <= y <= 32 and 1 <= count <= 4):
                raise _Refused

    def _parse(self, text: str) -> tuple[int, list[tuple[int, int, int]]]:
        try:
            data = bytes.fromhex(text)
        except ValueError:
            raise _Refused from None
        if len(data) != self.length or data[:16] != self._header():
            raise _Refused
        w = struct.unpack_from("<q", data, 16)[0]
        rows = [_ROW.unpack_from(data, 24 + 20 * i) for i in range(3)]
        self._check(w, rows)
        return w, rows

    def _evaluate(self, w: int, rows: list[tuple[int, int, int]]) -> list[int]:
        predictions = [nearest_even(w * x, self.scale) for x, _, _ in rows]
        gradients = [
            nearest_even((p - y) * x, self.scale)
            for p, (x, y, _) in zip(predictions, rows, strict=True)
        ]
        updates = [w - nearest_even(g, 4) for g in gradients]
        top = sum(u * count for u, (_, _, count) in zip(updates, rows, strict=True))
        bottom = sum(count for _, _, count in rows)
        return [*predictions, *gradients, *updates, top, bottom, nearest_even(top, bottom)]

    def __call__(self, operation: str, given: list[str]) -> Outcome:
        try:
            if operation == "round":
                n, d = map(int, given)
                return value(nearest_even(n, d))
            if operation == "encode":
                w, *flat = map(int, given)
                rows = [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]
                self._check(w, rows)
                body = struct.pack("<q", w) + b"".join(_ROW.pack(*row) for row in rows)
                return value((self._header() + body).hex())
            w, rows = self._parse(given[0])
            if operation == "decode":
                return value(w, *(item for row in rows for item in row))
            result = self._evaluate(w, rows)
            if operation == "evaluate":
                return value(*result)
            if operation == "public_inputs":
                signed = [w, *(item for row in rows for item in row), result[-1]]
                # Python's % is non-negative, which is z for z >= 0 and p - |z| otherwise.
                return value(self.domain, *(item % self.modulus for item in signed))
        except (_Refused, ValueError, IndexError):
            return rejected()
        raise ContractError("unknown_operation")
