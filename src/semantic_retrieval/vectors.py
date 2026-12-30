"""Checked whole-number vectors, kept per reader. No float decides an order."""

from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field
from heapq import nsmallest
from math import isqrt
from typing import Any

from fzkml_common import ContractError

from .provider import LARGEST, Answer, Model

ONE = 10_000
"""Similarity of a vector with itself."""


@dataclass(frozen=True)
class Vector:
    parts: "array[int]"
    square: int
    """Its length, squared."""


def checked(model: Model, answer: Answer, count: int) -> list[Vector]:
    """All or nothing: one bad vector says that the others cannot be trusted either."""
    if answer.model != model.digest:
        raise ContractError("model_changed")
    if len(answer.rows) != count:
        raise ContractError("vector_count_mismatch")
    return [_vector(model, row) for row in answer.rows]


def _vector(model: Model, row: Any) -> Vector:
    if not isinstance(row, Sequence) or isinstance(row, str | bytes) or len(row) != model.dimensions:
        raise ContractError("vector_size_mismatch")
    if any(type(part) is not int for part in row):  # Also refuses floats, NaN and True.
        raise ContractError("vector_not_whole_numbers")
    if max(row) > LARGEST or min(row) < -LARGEST:
        raise ContractError("vector_out_of_range")
    square = sum(part * part for part in row)
    if not square:
        raise ContractError("vector_empty")
    if model.normalization == "l2":
        slack = isqrt(model.dimensions) + 1  # More than rounding every part can change.
        if not max(1, LARGEST - slack) ** 2 <= square <= (LARGEST + slack) ** 2:
            raise ContractError("vector_not_normalized")
    return Vector(array("b", row), square)


def similarity(one: Vector, two: Vector) -> int:
    """Cosine in units of 1/10,000."""
    dot = sum(left * right for left, right in zip(one.parts, two.parts, strict=True))
    return dot * ONE // isqrt(one.square * two.square)


@dataclass
class Partition:
    """The vectors of what one reader may embed and search, by one model. Never shared between readers."""

    epoch: int = 0
    """Policy epoch in which it was last brought up to date."""
    vectors: dict[str, Vector] = field(default_factory=dict)

    @property
    def size(self) -> int:
        """Estimated bytes."""
        return 1000 + sum(self.vector_size(len(vector.parts)) for vector in self.vectors.values())

    @staticmethod
    def vector_size(dimensions: int) -> int:
        return 400 + dimensions

    @classmethod
    def estimate(cls, count: int, dimensions: int) -> int:
        return 1000 + count * cls.vector_size(dimensions)

    def nearest(self, question: Vector, least: int, limit: int) -> list[tuple[str, int]]:
        """Best first. Ties go by passage id."""
        near = (
            (key, value) for key, vector in self.vectors.items() if (value := similarity(question, vector)) >= least
        )
        return nsmallest(limit, near, key=lambda row: (-row[1], row[0]))
