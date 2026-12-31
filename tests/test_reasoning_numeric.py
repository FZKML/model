"""Exact and bounded local numeric tools for synthetic mathematical reasoning."""

from fractions import Fraction

from domain_reasoning.numeric import Tensor, matvec, quantize, weighted_mean
from support import ContractTest


class ExactNumeric(ContractTest):
    def test_exact_matrix_aggregation_and_rounding_chain(self) -> None:
        matrix = Tensor((2, 2), "one", (1, Fraction(1, 2), 0, 1))
        clients = [Tensor((2,), "seconds", (1, 1)), Tensor((2,), "seconds", (2, 2))]
        middle = weighted_mean([matvec(matrix, client) for client in clients], [3, 1])
        self.assertEqual(middle, Tensor((2,), "seconds", (Fraction(15, 8), Fraction(5, 4))))
        self.assertEqual(quantize(middle, 4), Tensor((2,), "seconds", (2, Fraction(5, 4))))

    def test_quantization_preserves_signed_ties_and_refuses_overflow(self) -> None:
        exact = Tensor((4,), "one", (Fraction(-5, 2), Fraction(-3, 2), Fraction(3, 2), Fraction(5, 2)))
        self.assertEqual(quantize(exact, 1, bits=3).values, (-2, -2, 2, 2))
        self.refused("numeric_overflow", quantize, Tensor((1,), "one", (Fraction(7, 2),)), 1, bits=3)
        self.refused("numeric_overflow", quantize, Tensor((1,), "one", (-5,)), 1, bits=3)

    def test_shapes_units_and_exact_types_fail_closed(self) -> None:
        for shape, values in (((0,), ()), ((True,), (1,)), ((17, 16), ()), ((2,), (1,))):
            self.refused("numeric_shape_invalid", Tensor, shape, "one", values)
        for value in (True, 1.0, "1"):
            self.refused("numeric_value_invalid", Tensor, (1,), "one", (value,))
        self.refused("numeric_value_too_large", Tensor, (1,), "one", (2**128,))
        self.refused("numeric_unit_invalid", Tensor, (1,), "m/s", (1,))
        self.refused("numeric_shape_mismatch", matvec, Tensor((1, 2), "one", (1, 1)), Tensor((1,), "one", (1,)))
        self.refused("numeric_unit_mismatch", matvec, Tensor((1, 1), "seconds", (1,)), Tensor((1,), "seconds", (1,)))
        self.refused("numeric_unit_mismatch", weighted_mean, [Tensor((1,), "seconds", (1,)),
                                                              Tensor((1,), "milliseconds", (1000,))], [1, 1])

    def test_aggregation_and_representation_bounds(self) -> None:
        tensor = Tensor((1,), "one", (3,))
        self.refused("numeric_shape_mismatch", weighted_mean, [tensor], [])
        for weight in (0, -1, True, 2**128):
            self.refused("numeric_weight_invalid", weighted_mean, [tensor], [weight])
        for scale, bits in ((0, 64), (2**32 + 1, 64), (1, 65), (True, 64)):
            self.refused("numeric_representation_invalid", quantize, tensor, scale, bits=bits)
        self.refused("numeric_value_too_large", matvec, Tensor((1, 1), "one", (2**127,)),
                     Tensor((1,), "one", (2,)))
