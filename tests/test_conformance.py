"""Conformance grading: separate axes, comparable contracts and fresh receipts (#29)."""

import json
import random
from collections.abc import Callable
from fractions import Fraction

from support import ACTOR, NOW, ContractTest, copy, digest
from toy_conformance import CONFIGURATION, IDENTITY, SPEC, graph

from conformance import Reading, answer, contract_from_graph, grade, hand_suite, published_suite, seal_report
from conformance.reading import nearest_even
from conformance.suite import wire
from fzkml_common import payload_digest, seal

CONTRACT = contract_from_graph(graph())
SUITE = hand_suite(CONTRACT)


def run(suite: dict = SUITE, asked: Callable | None = None) -> dict:
    return copy(answer(suite, asked or Reading(CONTRACT), identity=IDENTITY, configuration=CONFIGURATION))


def receipt(**changes: object) -> dict:
    want = next(c for c in SUITE["cases"] if c["operation"] == "verify")["expected"][0]["outcome"]
    return copy({
        "case": "verify:golden", "revision": "r1", "contract": CONTRACT["digest"],
        "relation": digest("c"), "key": digest("d"), "verifier": "synthetic:verifier",
        "public_inputs": want["value"], "result": "verified", "expires_at": None, **changes,
    })


def proved(**changes: object) -> dict:
    return {**run(), "relation": digest("c"), "key": digest("d"), "receipts": [receipt(**changes)]}


class Grading(ContractTest):
    def status(self, payload: dict, suite: dict = SUITE, at: str = NOW) -> dict[str, str]:
        self.report = grade(suite, payload, at=at)
        return {item["axis"]: item["status"] for item in self.report["axes"]}

    def problems(self) -> set[str]:
        return {item["code"] for item in self.report["problems"]}

    def test_agreement_leaves_the_other_axes_open(self) -> None:
        self.assertEqual(self.status(run()), {
            "arithmetic": "agrees", "serialization": "agrees", "proof_verification": "no_evidence",
            "protocol_security": "not_assessed", "independent_review": "not_obtained",
        })

    def test_everything_agreeing_is_still_no_decision(self) -> None:
        def record(kind: str, payload: dict) -> dict:
            return seal(kind=kind, subject_id=f"synthetic:{kind}", payload=payload, purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW)

        suite, good, bad = record("conformance.suite", SUITE), proved(), run()
        bad["observations"][0]["outcome"]["value"] = ["1"]
        report = seal_report(suite, record("conformance.run", good), actor=ACTOR, created_at=NOW)
        status = {item["axis"]: item["status"] for item in report["payload"]["axes"]}
        self.assertEqual(status["proof_verification"], "agrees")
        self.assertEqual(status["protocol_security"], "not_assessed")
        self.assertEqual(report["envelope"]["decision"]["outcome"], "NO_DECISION")
        report = seal_report(suite, record("conformance.run", bad), actor=ACTOR, created_at=NOW)
        self.assertEqual(report["envelope"]["decision"]["outcome"], "FAIL")
        self.refused("wrong_kind", seal_report, suite, suite, actor=ACTOR, created_at=NOW)
        altered = record("conformance.run", good)
        altered["payload"]["observations"].pop()
        self.refused("digest_mismatch", seal_report, suite, altered, actor=ACTOR, created_at=NOW)

    def test_other_rounding_rules_are_caught_at_ties(self) -> None:
        rules = {
            "floor": lambda n, d: n // d,
            "ties up": lambda n, d: (2 * n + d) // (2 * d),
            "truncate": lambda n, d: int(Fraction(n, d)),
            "ties away": lambda n, d: (2 * abs(n) + d) // (2 * d) * (1 if n >= 0 else -1),
        }
        for name, rule in rules.items():
            def asked(operation: str, given: list[str], rule: Callable = rule) -> dict:
                if operation == "round" and int(given[1]):
                    return {"state": "value", "value": [str(rule(*map(int, given)))]}
                return Reading(CONTRACT)(operation, given)

            with self.subTest(rule=name):
                self.assertEqual(self.status(run(asked=asked))["arithmetic"], "disagrees")
                self.assertTrue(any(p["case"].startswith("round:") for p in self.report["problems"]))

    def test_incompatible_contract_is_not_comparable(self) -> None:
        for field, value in (("version", "synthetic-1.0.1"), ("digest", digest("e")), ("scale", 32), ("rounding", "floor")):
            payload = run()
            payload["contract"][field] = value
            with self.subTest(field=field):
                status = self.status(payload)
                self.assertEqual({status[a] for a in ("arithmetic", "serialization", "proof_verification")}, {"not_comparable"})
                self.assertIn("incompatible_contract", self.problems())

    def test_run_of_an_older_suite_is_stale(self) -> None:
        later = copy(SUITE)
        later["cases"].pop()
        self.assertEqual(self.status(run(), later)["arithmetic"], "not_comparable")
        self.assertIn("stale_run", self.problems())

    def test_not_run_is_counted_and_never_agrees(self) -> None:
        payload = run()
        payload["observations"][0]["outcome"] = None
        payload["observations"].pop(1)
        self.assertEqual(self.status(payload)["arithmetic"], "incomplete")
        self.assertEqual(self.report["axes"][0]["not_run"], 2)
        self.assertEqual(self.status({**run(), "observations": []})["arithmetic"], "no_evidence")

    def test_optional_cases_may_stay_unrun(self) -> None:
        suite = copy(SUITE)
        suite["cases"][0]["mandatory"] = False
        payload = run(suite)
        payload["observations"].pop(0)
        self.assertEqual(self.status(payload, suite)["arithmetic"], "agrees")

    def test_self_graded_and_disputed_answers_do_not_count(self) -> None:
        mine = copy(SUITE)
        mine["suppliers"][0]["id"] = IDENTITY["id"]
        for case in mine["cases"]:
            case["expected"][0]["supplier"] = IDENTITY["id"]
        self.assertEqual(self.status(run(mine), mine)["arithmetic"], "no_evidence")
        self.assertIn("self_graded", self.problems())
        disputed = copy(SUITE)
        disputed["suppliers"].append({"id": "other", "kind": "hand_calculation", "revision": "1", "digest": None})
        disputed["cases"][0]["expected"].append({"supplier": "other", "outcome": {"state": "value", "value": ["7"]}})
        self.assertEqual(self.status(run(disputed), disputed)["arithmetic"], "incomplete")
        self.assertIn("suppliers_disagree", self.problems())

    def test_receipts(self) -> None:
        inputs = receipt()["public_inputs"]
        swapped = [inputs[0], inputs[1], inputs[2], inputs[4], inputs[3], *inputs[5:]]
        cases = [
            ("disagrees", "public_input_order", {"public_inputs": swapped}),
            ("disagrees", "public_input_mismatch", {"public_inputs": [*inputs[:-1], "10"]}),
            ("disagrees", "proof_rejected", {"result": "rejected"}),
            ("no_evidence", "stale_receipt", {"revision": "r0"}),
            ("no_evidence", "stale_receipt", {"contract": digest("e")}),
            ("no_evidence", "stale_receipt", {"relation": digest("e")}),
            ("no_evidence", "stale_receipt", {"key": digest("e")}),
            ("no_evidence", "expired_receipt", {"expires_at": NOW}),
        ]
        for status, code, change in cases:
            with self.subTest(code=code, change=sorted(change)):
                self.assertEqual(self.status(proved(**change))["proof_verification"], status)
                self.assertIn(code, self.problems())
                self.assertEqual(self.status(proved(**change))["arithmetic"], "agrees")

    def test_accepting_an_invalid_proof_disagrees(self) -> None:
        suite = copy(SUITE)
        case = next(c for c in suite["cases"] if c["operation"] == "verify")
        case["expected"][0]["outcome"] = {"state": "rejected", "value": []}
        payload = proved()
        payload["suite"] = payload_digest(suite)
        self.assertEqual(self.status(payload, suite)["proof_verification"], "disagrees")
        self.assertIn("accepted_invalid", self.problems())

    def test_malformed_metadata(self) -> None:
        def suite(change: Callable[[dict], object]) -> dict:
            value = copy(SUITE)
            change(value)
            return value

        def answered(change: Callable[[dict], object]) -> dict:
            value = run()
            change(value)
            return value

        suites = [
            ("duplicate_id", lambda s: s["cases"].append(s["cases"][0])),
            ("duplicate_id", lambda s: s["suppliers"].append(s["suppliers"][0])),
            ("unknown_supplier", lambda s: s["cases"][0]["expected"][0].update(supplier="nobody")),
            ("unknown_supplier", lambda s: s["cases"][0]["expected"].append(s["cases"][0]["expected"][0])),
            ("unpinned_supplier", lambda s: s["suppliers"][0].update(kind="published_vector")),
            ("malformed_outcome", lambda s: s["cases"][0]["expected"][0]["outcome"].update(value=[])),
            ("schema_violation", lambda s: s["cases"][0].update(operation="prove")),
            ("schema_violation", lambda s: s["cases"][0].update(expected=[])),
        ]
        runs = [
            ("unknown_or_repeated_case", lambda r: r["observations"].append(r["observations"][0])),
            ("unknown_or_repeated_case", lambda r: r["observations"][0].update(case="none")),
            ("unknown_or_repeated_case", lambda r: r["receipts"].extend([receipt(), receipt()])),
            ("unknown_or_repeated_case", lambda r: r["receipts"].append(receipt(case="round:8/16"))),
            ("receipt_required", lambda r: r["observations"].append({"case": "verify:golden", "outcome": None})),
            ("malformed_outcome", lambda r: r["observations"][0]["outcome"].update(value=[])),
            ("schema_violation", lambda r: r["configuration"].pop("flags")),
        ]
        for code, change in suites:
            with self.subTest(suite=code):
                self.refused(code, grade, suite(change), run(), at=NOW)
        for code, change in runs:
            with self.subTest(run=code):
                self.refused(code, grade, SUITE, answered(change), at=NOW)


class Contracts(ContractTest):
    def test_a_missing_or_conflicting_rule_refuses(self) -> None:
        self.assertEqual((CONTRACT["scale"], CONTRACT["public_inputs"][3]), (16, "y_i"))
        self.refused("incompatible_contract", contract_from_graph, graph(SPEC.replace("ties choose even", "ties choose odd")))
        self.refused("incompatible_contract", contract_from_graph, graph(prose="Nothing about order.\n"))
        self.refused("incompatible_contract", contract_from_graph, graph(), "another")

    def test_reading_refuses_another_rounding_rule(self) -> None:
        self.refused("incompatible_contract", Reading, {**CONTRACT, "rounding": "floor"})
        self.refused("unknown_operation", Reading(CONTRACT), "prove", [wire(CONTRACT, [0] + [0, 0, 1] * 3)])

    def test_published_vectors_must_name_this_contract(self) -> None:
        data = wire(CONTRACT, [1] + [0, 0, 1] * 3)
        trace = {"predictions": [0] * 3, "gradients": [0] * 3, "updates": [1] * 3, "numerator": 3, "denominator": 3, "output": 1}

        def read(path: str, contract: str = CONTRACT["digest"][7:]) -> bytes:
            refused = {"invalid": [{"hex": "00"}]} if "edges" in path else {"invalid_hex": [data[:-2]]}
            return json.dumps({
                "contract_sha256": contract, "fixture_version": "edges" if "edges" in path else "main",
                "valid": [{"canonical_hex": data, "expected": trace}], **refused,
            }).encode()

        suite = published_suite(CONTRACT, "r", read)
        report = grade(suite, run(suite), at=NOW)
        self.assertEqual([(a["cases"], a["agreed"]) for a in report["axes"][:2]], [(2, 2), (2, 2)])
        self.refused("incompatible_contract", published_suite, CONTRACT, "r", lambda path: read(path, "0" * 64))


class Arithmetic(ContractTest):
    def test_two_methods_agree_over_the_ledger(self) -> None:
        for d in (1, 2, 3, 4, 5, 7, 12, 16):
            for n in range(-3072, 3073):
                self.assertEqual(nearest_even(n, d), round(Fraction(n, d)), (n, d))

    def test_encoding_round_trip_and_rejection(self) -> None:
        reading, draw = Reading(CONTRACT), random.Random(29)
        for _ in range(200):
            numbers = [draw.randint(-32, 32)]
            for _ in range(3):
                numbers += [draw.randint(-32, 32), draw.randint(-32, 32), draw.randint(1, 4)]
            data = wire(CONTRACT, numbers)
            self.assertEqual(reading("encode", [str(n) for n in numbers])["value"], [data])
            self.assertEqual(reading("decode", [data])["value"], [str(n) for n in numbers])
        for given in ([], ["zz"], [""], ["00"]):
            self.assertEqual(reading("decode", given)["state"], "rejected")


class SupplierProvenance(ContractTest):
    def test_artifact_aliases_do_not_supply_independent_expectations(self) -> None:
        for first, second, expected in (
            (digest("d"), digest("d"), "single_source"),
            (None, None, "single_source"),
            (None, digest("d"), "cross_checked"),
            (digest("d"), digest("e"), "cross_checked"),
        ):
            with self.subTest(first=first, second=second):
                suite = copy(SUITE)
                suite["suppliers"][0]["digest"] = first
                suite["suppliers"].append(
                    {"id": "synthetic:alias", "kind": "hand_calculation", "revision": "2", "digest": second})
                for case in suite["cases"]:
                    case["expected"].append(case["expected"][0] | {"supplier": "synthetic:alias"})
                report = grade(suite, run(suite), at=NOW)
                self.assertEqual(report["assessments"][0]["status"], expected)
                self.assertEqual(report["axes"][0]["status"], "agrees")
                case = next(item for item in suite["cases"] if item["operation"] == "round")
                case["expected"][1]["outcome"] = {"state": "value", "value": ["123"]}
                conflict = grade(suite, run(suite), at=NOW)
                self.assertEqual(conflict["assessments"][0]["status"], "contradicted")
                self.assertIn("suppliers_disagree", {item["code"] for item in conflict["problems"]})

    def test_supplier_alias_of_the_implementation_is_excluded(self) -> None:
        suite = copy(SUITE)
        self.assertNotEqual(suite["suppliers"][0]["id"], IDENTITY["id"])
        suite["suppliers"][0]["digest"] = IDENTITY["digest"]
        report = grade(suite, run(suite), at=NOW)
        self.assertEqual(report["assessments"][0]["status"], "no_evidence")
        self.assertEqual(report["axes"][0]["status"], "no_evidence")

    def test_future_suite_or_run_cannot_support_a_current_report(self) -> None:
        def record(kind: str, payload: dict, when: str) -> dict:
            return seal(kind=kind, subject_id="synthetic:evidence", payload=payload, purpose="synthetic_test",
                        actor=ACTOR, policy_epoch=0, created_at=when)

        future = "2099-01-01T00:00:00Z"
        for suite_time, run_time in ((future, NOW), (NOW, future)):
            with self.subTest(suite=suite_time, run=run_time):
                self.refused("evidence_from_future", seal_report, record("conformance.suite", SUITE, suite_time),
                             record("conformance.run", proved(), run_time), actor=ACTOR, created_at=NOW)
        equal = seal_report(record("conformance.suite", SUITE, NOW), record("conformance.run", proved(), NOW),
                            actor=ACTOR, created_at=NOW)
        self.assertEqual(equal["envelope"]["decision"]["outcome"], "NO_DECISION")
