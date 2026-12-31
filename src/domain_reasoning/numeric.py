"""Bounded exact calculations for local reasoning over synthetic numeric inputs."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import prod

from fzkml_common import ContractError

_ELEMENTS = 256
_BITS = 128
_UNIT = re.compile(r"[a-z][a-z0-9_]{0,31}")


@dataclass(frozen=True)
class Tensor:
    """A small vector or matrix of exact values in a named unit, in row-major order."""

    shape: tuple[int, ...]
    unit: str
    values: tuple[Fraction | int, ...]

    def __post_init__(self) -> None:
        if (type(self.shape) is not tuple or not 1 <= len(self.shape) <= 2
                or any(type(n) is not int or not 1 <= n <= _ELEMENTS for n in self.shape)
                or prod(self.shape) > _ELEMENTS):
            raise ContractError("numeric_shape_invalid")
        if type(self.values) is not tuple or len(self.values) != prod(self.shape):
            raise ContractError("numeric_shape_invalid")
        if type(self.unit) is not str or not _UNIT.fullmatch(self.unit):
            raise ContractError("numeric_unit_invalid")
        if any(type(value) not in (int, Fraction) for value in self.values):
            raise ContractError("numeric_value_invalid")
        if any(max(value.numerator.bit_length(), value.denominator.bit_length()) > _BITS for value in self.values):
            raise ContractError("numeric_value_too_large")


def matvec(matrix: Tensor, vector: Tensor) -> Tensor:
    """Apply a dimensionless matrix to a vector, preserving the vector's unit."""
    if len(matrix.shape) != 2 or vector.shape != (matrix.shape[1],):
        raise ContractError("numeric_shape_mismatch")
    if matrix.unit != "one":
        raise ContractError("numeric_unit_mismatch")
    rows, columns = matrix.shape
    values = tuple(sum(a * b for a, b in zip(matrix.values[i * columns:(i + 1) * columns], vector.values))
                   for i in range(rows))
    return Tensor((rows,), vector.unit, values)


def weighted_mean(tensors: Sequence[Tensor], weights: Sequence[int]) -> Tensor:
    """Aggregate equally shaped, same-unit tensors with exact nonnegative integer weights."""
    if not 1 <= len(tensors) <= _ELEMENTS or len(tensors) != len(weights):
        raise ContractError("numeric_shape_mismatch")
    if any(type(w) is not int or w < 0 or w.bit_length() > _BITS for w in weights):
        raise ContractError("numeric_weight_invalid")
    total = sum(weights)
    if total == 0:
        raise ContractError("numeric_weight_invalid")
    first = tensors[0]
    if any(tensor.shape != first.shape for tensor in tensors):
        raise ContractError("numeric_shape_mismatch")
    if any(tensor.unit != first.unit for tensor in tensors):
        raise ContractError("numeric_unit_mismatch")
    return Tensor(first.shape, first.unit, tuple(
        Fraction(sum(w * value for w, value in zip(weights, column)), total)
        for column in zip(*(tensor.values for tensor in tensors))
    ))


def quantize(tensor: Tensor, scale: int, *, bits: int = 64) -> Tensor:
    """Round to multiples of 1/scale with exact rational ties-to-even."""
    if type(scale) is not int or not 1 <= scale <= 2**32 or type(bits) is not int or not 1 <= bits <= 64:
        raise ContractError("numeric_representation_invalid")
    low, high = -(1 << (bits - 1)), 1 << (bits - 1)
    values = []
    for value in tensor.values:
        quantized = round(value * scale)
        if not low <= quantized < high:
            raise ContractError("numeric_overflow")
        values.append(Fraction(quantized, scale))
    return Tensor(tensor.shape, tensor.unit, tuple(values))
