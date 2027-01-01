"""Exact bounded arithmetic for the synthetic relation oracle."""

from collections.abc import Mapping, Sequence
from fractions import Fraction
from math import prod
from typing import Any

from fzkml_common import ContractError

from ..reading import nearest_even


def _bounded(value: int, limit: int, code: str) -> int:
    if type(value) is not int or abs(value) > limit:
        raise ContractError(code)
    return value


def quantize(numerator: int, denominator: int, *, scale: int, bound: int) -> tuple[int, Fraction]:
    """Quantize a rational with ties to even and return the exact absolute error."""
    if (type(denominator) is not int or denominator <= 0
            or type(scale) is not int or not 1 <= scale <= 65536
            or type(bound) is not int or not 1 <= bound <= 2**31 - 1
            or type(numerator) is not int):
        raise ContractError("invalid_quantization")
    encoded = _bounded(nearest_even(numerator * scale, denominator), bound, "quantization_overflow")
    return encoded, abs(Fraction(encoded, scale) - Fraction(numerator, denominator))


def layout(operation: str, dimensions: list[int]) -> tuple[dict[str, list[int]], list[int]]:
    """Return canonical row-major witness and output shapes for an operation."""
    if operation == "quantized_linear" and len(dimensions) == 2:
        rows, columns = dimensions
        return {"features": [columns], "weights": [rows, columns], "bias": [rows]}, [rows]
    if operation == "tensor_add":
        return {"left": dimensions, "right": dimensions}, dimensions
    if operation == "bounded_sum" and len(dimensions) == 1:
        return {"values": dimensions}, [1]
    if operation == "m5_inference" and dimensions == [2]:
        return {"weights": [4], "features": [1]}, [1]
    raise ContractError("unsupported_relation_layout")


def _accumulate(values: Sequence[int], bound: int, *, start: int = 0) -> int:
    total = start
    for value in values:
        total = _bounded(total + value, bound, "accumulator_overflow")
    return total


def _multiply(left: int, right: int, bound: int) -> int:
    return _bounded(left * right, bound, "product_overflow")


def evaluate_payload(payload: dict[str, Any], witness: Mapping[str, Sequence[int]]) -> list[int]:
    """Evaluate an already validated payload with ephemeral synthetic witness values."""
    operation = payload["operation"]
    numeric = payload["numeric"]
    shapes = payload["witness_shapes"]
    if not isinstance(witness, Mapping) or witness.keys() != shapes.keys():
        raise ContractError("witness_shape_mismatch")
    for role, shape in shapes.items():
        values = witness[role]
        if not isinstance(values, (tuple, list)) or len(values) != prod(shape):
            raise ContractError("witness_shape_mismatch")
        bound = numeric["weight_bound"] if role in ("weights", "bias") else numeric["input_bound"]
        for value in values:
            _bounded(value, bound, "invalid_witness_value")

    scale = numeric["scale"]
    products = numeric["product_bound"]
    accumulator = numeric["accumulator_bound"]
    if operation == "quantized_linear":
        rows, columns = payload["dimensions"]
        features = witness["features"]
        weights = witness["weights"]
        outputs = []
        for row in range(rows):
            terms = [_multiply(features[i], weights[row * columns + i], products) for i in range(columns)]
            bias = _multiply(witness["bias"][row], scale, products)
            total = _accumulate(terms, accumulator, start=_bounded(bias, accumulator, "accumulator_overflow"))
            outputs.append(nearest_even(total, scale))
    elif operation == "tensor_add":
        outputs = [_bounded(left + right, accumulator, "accumulator_overflow")
                   for left, right in zip(witness["left"], witness["right"], strict=True)]
    elif operation == "bounded_sum":
        outputs = [_accumulate(witness["values"], accumulator)]
    elif operation == "m5_inference":
        a, b, c, d = witness["weights"]
        [x] = witness["features"]
        left = _multiply(c, max(_multiply(a, x, products), 0), products)
        right = _multiply(d, max(_multiply(b, x, products), 0), products)
        outputs = [_accumulate([left, right], accumulator)]
    else:
        raise ContractError("unsupported_relation_layout")
    return [_bounded(value, numeric["output_bound"], "output_overflow") for value in outputs]
