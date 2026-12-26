"""Aggregation arithmetic, refusals of overflow, and four assessments that never merge (#29)."""

import json
from collections.abc import Callable
from fractions import Fraction
from math import isqrt
from random import Random
from typing import Any

from support import NOW, ContractTest, copy, digest
from toy_conformance import CONFIGURATION, IDENTITY, aggregation_text

from conformance import (
    AggregationReading, aggregation_contract, aggregation_suite, answer, grade, published_aggregation_suite,
)
from conformance.aggregation import _STATED, SENSITIVITY, SUBGROUP, reconstruct, release, table
from conformance.reading import rejected, value

RAW = aggregation_text()
CONTRACT = aggregation_contract(RAW)
SUITE = aggregation_suite(CONTRACT)
Asked = Callable[[str, list[str]], dict[str, Any]]


class Aggregation(ContractTest):
    def report(self, asked: Asked | None = None, suite: dict = SUITE, **changes: Any) -> dict[str, Any]:
        run = copy(answer(suite, asked or AggregationReading(), identity=IDENTITY, configuration=CONFIGURATION))
        return grade(suite, {**run, **changes}, at=NOW)

    def said(self, report: dict[str, Any]) -> dict[str, str]:
        return {item["question"]: item["status"] for item in report["assessments"]}

    def test_the_reading_answers_every_hand_case(self) -> None:
        report = self.report()
        self.assertEqual(report["problems"], [])
        self.assertEqual(self.said(report), {
            "mathematical_correctness": "single_source", "implementation_conformance": "agrees_on_cases",
            "proof_validity": "no_evidence", "privacy_assurance": "not_assessed",
        })

    def test_plausible_mistakes_are_caught(self) -> None:
        right = AggregationReading()

        def swap(operation: str, change: Callable[[list[int]], dict[str, Any]]) -> Asked:
            return lambda op, given: change([int(n) for n in given]) if op == operation else right(op, given)

        def ties_up(n: list[int]) -> dict[str, Any]:
            total = sum(n[:3])
            if not all(1 <= c <= 4 for c in n[:3]) or not 0 <= n[3] <= 160 * total:
                return rejected()
            return value(n[3] - 80 * total, total, (2 * (n[3] - 80 * total) + total) // (2 * total))

        def signed(n: list[int]) -> dict[str, Any]:  # Reads a wrapped sum as a negative number.
            return right("decode_sum", [*map(str, n[:3]), str(n[3] - SUBGROUP if n[3] > SUBGROUP // 2 else n[3])]) \
                if n[3] != SUBGROUP - 1 else value(-321, 4, -80)

        mistakes = {
            "ties up": (swap("decode_sum", ties_up), {"decode_sum:tie-down", "decode_sum:negative-tie-down"}),
            "cut to 64 bits": (swap("decode_sum", lambda n: right("decode_sum", [*map(str, n[:3]), str(n[3] % 2**64)])),
                               {"decode_sum:low-64-bits-look-valid"}),
            "wrapped sum": (swap("decode_sum", signed), {"decode_sum:wrapped-below-zero"}),
            "reduces shares": (swap("reconstruct", lambda n: right("reconstruct", [str(m % SUBGROUP) if k % 2 else str(m)
                                                                                   for k, m in enumerate(n)])),
                               {"reconstruct:unreduced"}),
            "no parent range": (swap("release", lambda n: value(-102, 3, -34) if n[0] == -32 else right("release", list(map(str, n)))),
                                {"release:outside-parent-range"}),
        }
        for name, (asked, caught) in mistakes.items():
            with self.subTest(name):
                report = self.report(asked)
                self.assertLessEqual(caught, {item["case"] for item in report["problems"]})
                self.assertEqual(self.said(report)["implementation_conformance"], "disagrees")
                self.assertEqual(self.said(report)["mathematical_correctness"], "single_source")

    def test_shares_against_rational_arithmetic(self) -> None:
        draw = Random(29)
        for _ in range(300):
            secret, slope = draw.randrange(2000), draw.randrange(SUBGROUP)
            i, j = draw.sample((1, 2, 3), 2)
            self.assertEqual(reconstruct(i, (secret + slope * i) % SUBGROUP, j, (secret + slope * j) % SUBGROUP), secret)
        for _ in range(300):
            w, weights = draw.randint(-32, 32), [draw.randint(1, 4) for _ in range(3)]
            rows = [draw.randint(-32, 32) for _ in range(6)]
            updates = [w - round(Fraction(round(Fraction((round(Fraction(w * x, 16)) - y) * x, 16)), 4))
                       for x, y in zip(rows[::2], rows[1::2], strict=True)]
            top = sum(c * u for c, u in zip(weights, updates, strict=True))
            mean = round(Fraction(top, sum(weights)))
            given = [str(n) for n in (w, *weights, *rows)]
            want = value(top, sum(weights), mean) if abs(mean) <= 32 else rejected()
            self.assertEqual(AggregationReading()("release", given), want)

    def test_the_field_is_the_stated_one(self) -> None:
        # The curve has 8 * SUBGROUP points, and Hasse's bound ties that to the BN254 scalar field.
        p = 21888242871839275222246405745257275088548364400416034343698204186575808495617
        self.assertLessEqual(abs(8 * SUBGROUP - p - 1), 2 * isqrt(p) + 1)
        self.assertTrue(all(pow(base, SUBGROUP - 1, SUBGROUP) == 1 for base in (2, 3, 5, 7)))

    def test_published_rounds_tables_and_a_changed_digest(self) -> None:
        def record(**changes: str) -> bytes:
            fields = {"local_update_table_sha256": table("local_update"), "round_even_table_sha256": table("round"),
                      "decode_table_sha256": table("decode_sum")}
            return json.dumps({
                "version": "synthetic", "released_function": {**fields, **changes},
                "results": {"max_weighted_sum_sensitivity": {"weighted_sum": 200}, "max_model_sensitivity": {"model": 34}},
                "runtime_rounds": [
                    {"parent": 0, "weights": [1, 1, 1], "records": [[0, 0]] * 3, "weighted_sum": 0, "denominator": 3,
                     "model": 0, "status": "released"},
                    {"parent": -32, "weights": [1, 1, 1], "records": [[-12, 32]] * 3, "weighted_sum": -102,
                     "denominator": 3, "model": None, "status": "aborted-out-of-range"},
                ],
            }).encode()

        def read(raw: bytes) -> Callable[[str], bytes]:
            return lambda path: raw if path == SENSITIVITY else b""

        suite = published_aggregation_suite(CONTRACT, "r", read(record()))
        self.assertEqual(self.report(suite=suite)["problems"], [])
        changed = published_aggregation_suite(CONTRACT, "r", read(record(decode_table_sha256="0" * 64)))
        self.assertEqual(self.report(suite=changed)["problems"], [{"code": "wrong_answer", "case": "table:decode_sum"}])

    def test_a_contract_that_says_something_else_is_refused(self) -> None:
        for field in _STATED:
            spec = json.loads(RAW)
            spec[field] = "ties away from zero"
            self.refused("incompatible_contract", aggregation_contract, json.dumps(spec).encode())

    def test_malformed_questions(self) -> None:
        asked = AggregationReading()
        for operation, given in (("local_update", ["1"]), ("decode_sum", ["1", "1", "1"]), ("release", ["0"]),
                                 ("reconstruct", ["x", "1", "2", "3"]), ("decode_sum", ["1", "1", "1", "1", "1"])):
            self.assertEqual(asked(operation, given), rejected(), operation)
        self.refused("unknown_operation", asked, "prove", [])
        self.refused("unknown_table", table, "squares")
        with self.assertRaises(Exception):
            release(0, [1, 1, 1], [0] * 5)

    def test_who_supplied_the_expected_answer_is_its_own_question(self) -> None:
        suite = copy(SUITE)
        suite["suppliers"].append({"id": "synthetic:second", "kind": "second_implementation", "revision": "1", "digest": digest("e")})
        for case in suite["cases"]:
            case["expected"].append({"supplier": "synthetic:second", "outcome": case["expected"][0]["outcome"]})
        self.assertEqual(self.said(self.report(suite=suite))["mathematical_correctness"], "cross_checked")
        wrong = copy(suite)
        wrong["cases"][0]["expected"][1]["outcome"] = value(1)
        said = self.said(self.report(suite=wrong))
        self.assertEqual((said["mathematical_correctness"], said["implementation_conformance"]), ("contradicted", "incomplete"))
        # An implementation cannot vouch for the answers it is measured against.
        own = {**IDENTITY, "id": "reader:hand"}
        self.assertEqual(self.said(self.report(implementation=own))["mathematical_correctness"], "no_evidence")
        self.assertEqual(self.said(self.report(contract={**CONTRACT, "version": "other"}))["implementation_conformance"],
                         "not_comparable")

    def test_older_suites_still_load_without_the_new_operations(self) -> None:
        self.refused("schema_violation", grade, {**copy(SUITE), "schema_version": "1.0.0"}, {}, at=NOW)
        self.refused("unknown_schema", grade, {**copy(SUITE), "schema_version": "9.0.0"}, {}, at=NOW)
        self.refused("schema_violation", grade, [SUITE], {}, at=NOW)
