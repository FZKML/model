import unittest
from fractions import Fraction

import toy_formal as toy
from support import ACTOR, NOW, ContractTest, copy, digest
from toy_spec import FILES

from formal import judge, read, seal_conclusion
from fzkml_common import payload_digest, seal, verify

KERNELS = ("lean", "rocq", "isabelle")


def conclude(tool="lean", *, found=None, item=None, receipt=None, **options):  # type: ignore[no-untyped-def]
    found = found or toy.graph()
    item = item or toy.statement(tool)
    options = {**toy.CURRENT, "target": toy.target(found), **options}
    return judge(item, receipt or toy.receipt(tool, item), found, **options)


class Readers(ContractTest):
    def test_each_tool_hides_something_else(self) -> None:
        lean = read("lean", "t", "'t' depends on axioms: [propext,\n sorryAx,\n t._native.native_decide.ax_1]")
        self.assertEqual({kind for _, kind in lean.assumptions}, {"axiom", "admitted", "native_evaluation"})
        # Rocq prints an admitted lemma as an axiom.
        rocq = read("rocq", "t", "Axioms:\nhelper : forall n : Z,\n  n = n\nother : nat")
        self.assertEqual(rocq.assumptions, (("helper", "axiom"), ("other", "axiom")))
        self.assertEqual(read("isabelle", "t", "oracles: Pure.skip_proof").assumptions, (("Pure.skip_proof", "admitted"),))
        # Isabelle, Verus and SMT do not print everything they assume.
        for tool in ("isabelle", "verus", "smt"):
            text = toy.TOOLS[tool][3]
            self.assertFalse(read(tool, "t", text).complete)
            self.assertTrue(read(tool, "t", text, declared=[]).complete)
        for tool in ("lean", "rocq"):
            self.assertTrue(read(tool, toy.NAME, toy.TOOLS[tool][3]).complete)

    def test_anything_unfamiliar_is_an_error(self) -> None:
        cases = {
            "lean": ["", "ok", "'other' does not depend on any axioms", "t.lean:1:0: error: unknown",
                     "'t' does not depend on any axioms\n'u' depends on axioms: [sorryAx]", "'t' depends on axioms: []"],
            "rocq": ["", "Axioms:", "Closed under the global context\nAxioms:\nx : nat", "Error: no such constant"],
            "isabelle": ["", "proved", "oracles: a\nerror: b"],
            "verus": ["", "verification results:: 0 verified, 0 errors", "note: 1 verified, 0 errors"],
            "smt": ["", "unsat\nsat", "unsat\nunsat", '(error "line 1")\nunsat', "UNSAT", 'sat\n(error "x")'],
        }
        for tool, texts in cases.items():
            for text in texts:
                with self.subTest(tool=tool, text=text):
                    self.assertEqual(read(tool, "t", text).result, "error")
        self.refused("unknown_tool", read, "oracle", "t", "yes")

    def test_no_answer_is_not_a_proof(self) -> None:
        for tool, text, result in (
            ("lean", "t.lean:1:0: error: (deterministic) timeout at `whnf`", "timeout"),
            ("verus", "error: t: Resource limit (rlimit) exceeded", "timeout"),
            ("verus", "verification results:: 3 verified, 1 errors", "failed"),
            ("smt", 'unknown\n(:reason-unknown "timeout")', "timeout"),
            ("smt", 'unknown\n(:reason-unknown "(incomplete quantifiers)")', "unknown"),
            ("smt", "timeout", "timeout"),
        ):
            with self.subTest(text=text):
                self.assertEqual(read(tool, "t", text, declared=[]).result, result)
                self.assertEqual(conclude(tool, receipt=toy.receipt(tool, text=text))["level"], "none")


class Levels(ContractTest):
    def test_one_level_per_kind_of_evidence(self) -> None:
        for tool in toy.TOOLS:
            with self.subTest(tool=tool):
                got = conclude(tool)
                self.assertEqual(got["level"], "bounded_search" if tool == "smt" else "checked_theorem")
                self.assertEqual(got["basis"], "kernel" if tool in KERNELS else "solver")
                self.assertEqual((got["transfer"], got["problems"]), ("blocked", ["no_correspondence"]))
        idle = toy.receipt("lean")
        idle.update(result="not_run", assumptions_reported=False)
        self.assertEqual(conclude(receipt=idle)["level"], "unchecked_suggestion")
        idle["statement"] = digest("0")
        self.assertEqual(conclude(receipt=idle)["level"], "none")

    def test_the_property_is_finite_and_true(self) -> None:
        # Python rounds a Fraction to nearest, ties to even. This is a check, not a proof.
        self.assertTrue(all(-4 <= round(Fraction(n, 2)) <= 4 for n in range(-8, 9)))

    def test_admitted_or_unlisted_assumptions_leave_no_theorem(self) -> None:
        for tool, text, declared, code in (
            ("lean", "'halve_range' depends on axioms: [sorryAx]", None, "admitted_lemma"),
            ("lean", "'halve_range' depends on axioms: [Classical.choice]", None, "unsupported_assumption"),
            ("lean", "'halve_range' depends on axioms: [Lean.ofReduceBool]", None, "trusted_base_incomplete"),
            ("rocq", "Axioms:\nhelper : nat", None, "unsupported_assumption"),
            ("isabelle", "oracles: skip_proof", (), "admitted_lemma"),
            ("isabelle", "oracles:", [("my_axiom", "axiom")], "unsupported_assumption"),
            ("isabelle", "oracles:", None, "assumptions_not_reported"),
            ("verus", toy.TOOLS["verus"][3], [("halve", "trusted_body")], "unsupported_assumption"),
            ("verus", toy.TOOLS["verus"][3], [("halve", "admitted")], "admitted_lemma"),
            ("verus", toy.TOOLS["verus"][3], None, "assumptions_not_reported"),
            ("smt", "unsat", [("lemma", "axiom")], "unsupported_assumption"),
        ):
            with self.subTest(tool=tool, code=code):
                got = conclude(tool, receipt=toy.receipt(tool, text=text, declared=declared))
                self.assertEqual(got["level"], "none")
                self.assertIn(code, got["problems"])

    def test_an_allowed_name_does_not_excuse_an_admitted_lemma(self) -> None:
        item = toy.statement("lean")
        item["allowed_assumptions"] = ["sorryAx"]
        got = conclude(item=item, receipt=toy.receipt("lean", item, "'halve_range' depends on axioms: [sorryAx]"))
        self.assertIn("admitted_lemma", got["problems"])

    def test_every_pin_of_the_receipt_counts(self) -> None:
        def changed(path, value, tool="lean"):  # type: ignore[no-untyped-def]
            receipt = toy.receipt(tool)
            place = receipt
            for key in path[:-1]:
                place = place[key]
            place[path[-1]] = value
            return conclude(tool, receipt=receipt)

        for path, value, code in (
            (["statement"], digest("0"), "statement_mismatch"),
            (["formal_digest"], digest("0"), "statement_mismatch"),
            (["proof"], digest("0"), "proof_changed"),
            (["toolchain", "library_lock"], digest("0"), "library_changed"),
            (["toolchain", "version"], "4.0.1-mock", "unapproved_checker"),
            (["dependencies", 0, "state"], "admitted", "admitted_lemma"),
            (["dependencies", 0, "state"], "unchecked", "unchecked_dependency"),
            (["trusted_base"], [], "trusted_base_incomplete"),
            (["recheck"], {"checker": "second", "version": "1", "accepted": False}, "recheck_rejected"),
            (["result"], "no_counterexample", "result_does_not_fit_tool"),
        ):
            with self.subTest(path=path):
                got = changed(path, value)
                self.assertEqual(got["level"], "none")
                self.assertIn(code, got["problems"])
        for path, value, code in (
            (["negated_query"], None, "query_not_negated"),
            (["negated_query"], False, "query_not_negated"),
            (["scope"], None, "search_scope_missing"),
            (["result"], "proved", "result_does_not_fit_tool"),
        ):
            with self.subTest(path=path):
                self.assertIn(code, changed(path, value, "smt")["problems"])

    def test_a_search_covers_only_what_it_searched(self) -> None:
        receipt = toy.receipt("smt")
        self.assertNotIn("search_smaller_than_statement", conclude("smt", receipt=receipt)["gaps"])
        for scope in ([{"variable": "n", "low": -7, "high": 8}], []):
            self.assertIn(
                "search_smaller_than_statement", conclude("smt", receipt={**receipt, "scope": scope})["gaps"]
            )

    def test_only_a_usable_counterexample_refutes(self) -> None:
        receipt = toy.receipt("smt", text="sat\n((n 7))")
        self.assertIn("statement_refuted", conclude("smt", receipt=receipt)["problems"])
        wide = {**receipt, "scope": [{"variable": "n", "low": -9, "high": 8}]}
        for other in (wide, {**receipt, "negated_query": False}, {**receipt, "statement": digest("0")}):
            found = conclude("smt", receipt=other)["problems"]
            self.assertIn("counterexample_not_usable", found)
            self.assertNotIn("statement_refuted", found)


class Transfer(ContractTest):
    def reviewed(self, tool="lean", **options):  # type: ignore[no-untyped-def]
        item = toy.statement(tool)
        return conclude(tool, item=item, correspondence=toy.correspondence(item, reviewer="synthetic:reviewer"), **options)

    def test_a_cited_review_is_the_most_this_module_reports(self) -> None:
        got = self.reviewed()
        self.assertEqual((got["transfer"], got["problems"]), ("awaiting_review_confirmation", []))
        self.assertEqual(got["correspondence_state"], "review_cited")
        # The synthetic contract still has an open obligation, and nobody modelled the binary.
        self.assertEqual(got["first_gap"], "obligation")
        self.assertIn("compiled_artifact_not_modeled", got["gaps"])
        self.assertIn("semantics_differ", got["gaps"])
        # A search does not transfer, however well reviewed.
        self.assertEqual(self.reviewed("smt")["transfer"], "blocked")

    def test_changed_code_blocks_transfer_but_not_the_theorem(self) -> None:
        edited = toy.graph(host_rs=FILES["host.rs"] + "// edited\n")
        for options in ({"found": edited}, {"target": None}, {"target": digest("0")}):
            got = self.reviewed(**options)
            self.assertEqual((got["level"], got["transfer"]), ("checked_theorem", "blocked"))
            self.assertIn("target_changed", got["problems"])
            self.assertEqual(got["correspondence_state"], "stale")

    def test_a_receipt_for_other_code_does_not_transfer(self) -> None:
        item = toy.statement("verus")
        receipt = {**toy.receipt("verus", item), "target_digest": digest("0")}
        self.assertIn("target_mismatch", conclude("verus", item=item, receipt=receipt)["problems"])

    def test_changed_or_contradicted_specification(self) -> None:
        wider = toy.graph(spec_json=FILES["spec.json"].replace("[-8, 8]", "[-9, 9]"))
        got = self.reviewed(found=wider)
        self.assertLessEqual({"specification_changed", "domain_smaller_than_specification"}, set(got["problems"]))
        drift = toy.graph(circuit_rs=FILES["circuit.rs"].replace("even", "up"))
        self.assertIn("specification_contradicted", self.reviewed(found=drift)["problems"])

    def test_a_property_the_statement_does_not_model(self) -> None:
        for asked in ("privacy", "security", "constraint_soundness", "side_channel"):
            got = self.reviewed(asked=asked)
            self.assertEqual((got["transfer"], got["problems"]), ("blocked", ["property_not_modeled"]))

    def test_correspondence_needs_somebody_else(self) -> None:
        item = toy.statement("lean")
        for made, code in (
            (toy.correspondence(item), "correspondence_not_reviewed"),
            (toy.correspondence(item, reviewer="synthetic:author"), "self_review"),
            (toy.correspondence(item, reviewer="synthetic:reviewer", decision="rejected"), "correspondence_rejected"),
        ):
            self.assertEqual(conclude(item=item, correspondence=made)["problems"], [code])
        late = toy.correspondence(item, reviewer="synthetic:reviewer")
        late["mapping"][0]["code"] = "host.rs: something else"
        self.assertEqual(conclude(item=item, correspondence=late)["problems"], ["correspondence_review_stale"])

    def test_missing_links_are_named(self) -> None:
        got = conclude(found=toy.graph(host_rs="fn other() {}\n"))
        self.assertIn("implementation_unknown", got["gaps"])
        item = toy.statement("lean")
        item["hypotheses"][0]["witness"] = None
        item["domain"][0]["node"] = None
        self.assertLessEqual({"possibly_vacuous", "domain_not_linked"}, set(conclude(item=item)["gaps"]))

    def test_a_statement_about_nothing(self) -> None:
        item = toy.statement("lean")
        item["domain"][0].update(low=1, high=0)
        self.refused("empty_domain", conclude, item=item)
        item = toy.statement("lean")
        item["unmodeled"] = []
        self.refused("schema_violation", conclude, item=item)

    def test_the_remaining_refusals(self) -> None:
        item = toy.statement("lean")
        item["specification"]["repository"] = "example.invalid/other"
        self.assertIn("wrong_repository", conclude(item=item)["problems"])
        item = toy.statement("lean")
        item["domain"][0]["node"] = "toy:spec/rounding"
        self.assertIn("domain_not_specified", conclude(item=item)["problems"])
        item["domain"] *= 2
        self.refused("duplicate_id", conclude, item=item)
        self.assertIn("semantic_differences_listed", self.reviewed()["gaps"])
        self.assertIn("output_does_not_name_statement", conclude("rocq")["gaps"])
        for result, code in (
            ("timeout", "checker_timeout"), ("failed", "proof_failed"), ("unknown", "solver_unknown"),
            ("error", "output_not_understood"),
        ):
            self.assertIn(code, conclude(receipt={**toy.receipt("lean"), "result": result})["problems"])

    def test_only_mock_receipts_exist(self) -> None:
        self.refused("schema_violation", conclude, receipt={**toy.receipt("lean"), "mock": False})


class Sealing(ContractTest):
    def test_outcomes(self) -> None:
        def record(kind, payload):  # type: ignore[no-untyped-def]
            return seal(
                kind=kind, subject_id="synthetic:formal", payload=payload, purpose="synthetic_test",
                actor=ACTOR, policy_epoch=0, created_at=NOW,
            )

        found = toy.graph()
        for text, outcome in (("unsat", "NO_DECISION"), ("sat", "FAIL"), ("unknown", "NO_DECISION")):
            item = toy.statement("smt")
            parts = [
                record("formal.statement", item),
                record("formal.receipt", toy.receipt("smt", item, text)),
                record("spec_graph.graph", copy(found.payload)),
            ]
            options = {**toy.CURRENT, "target": toy.target(found), "actor": ACTOR, "created_at": NOW}
            sealed = seal_conclusion(*parts, **options)
            verify(sealed)
            self.assertEqual(sealed["envelope"]["decision"]["outcome"], outcome)
            self.assertEqual(sealed["payload"]["statement"], payload_digest(item))
        altered = copy(parts[1])
        altered["payload"]["assumptions"] = [{"name": "sorryAx", "kind": "admitted"}]
        self.refused("digest_mismatch", seal_conclusion, parts[0], altered, parts[2], **options)
        self.refused("wrong_kind", seal_conclusion, parts[1], parts[0], parts[2], **options)


if __name__ == "__main__":
    unittest.main()
