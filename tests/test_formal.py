import unittest
from fractions import Fraction

import toy_formal as toy
from support import ACTOR, NOW, ContractTest, copy, digest
from toy_spec import FILES

from formal import judge, portfolio, read, seal_conclusion, seal_portfolio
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
    def test_future_evidence_cannot_backdate_a_conclusion_or_portfolio(self) -> None:
        future = "2099-01-01T00:00:00Z"

        def record(kind, payload, time=NOW):
            return seal(kind=kind, subject_id="synthetic:formal", payload=payload, purpose="synthetic_test",
                        actor=ACTOR, policy_epoch=0, created_at=time)

        graph = toy.graph()
        item, transcript = toy.exact("lean")
        inputs = [
            ("formal.statement", item),
            ("formal.receipt", transcript),
            ("spec_graph.graph", graph.payload),
            ("formal.correspondence", toy.correspondence(item, reviewer="synthetic:reviewer")),
        ]
        options = {**toy.CURRENT, "target": toy.target(graph), "actor": ACTOR, "created_at": NOW}
        for index, (kind, _) in enumerate(inputs):
            with self.subTest(kind=kind):
                dated = [record(name, body, future if pos == index else NOW)
                         for pos, (name, body) in enumerate(inputs)]
                self.refused("evidence_from_future", seal_conclusion, *dated[:3], correspondence=dated[3], **options)

        statement, receipt, base, correspondence = [record(kind, body) for kind, body in inputs]
        done = seal_conclusion(statement, receipt, base, correspondence=correspondence,
                               **(options | {"created_at": future}))
        self.refused("evidence_from_future", seal_portfolio, [done], base, actor=ACTOR, created_at=NOW)
        later = record("spec_graph.graph", graph.payload, future)
        self.refused("evidence_from_future", seal_portfolio, [], later, actor=ACTOR, created_at=NOW)
        self.assertEqual(seal_portfolio([done], base, actor=ACTOR, created_at=future)
                         ["envelope"]["decision"]["outcome"], "NO_DECISION")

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


class Obligations(ContractTest):
    def exact(self, tool="lean", **changes):  # type: ignore[no-untyped-def]
        item, receipt = toy.exact(tool)
        for key, value in changes.items():
            receipt[key] = value
        return conclude(tool, item=item, receipt=receipt)

    def test_the_best_result_still_leaves_a_list(self) -> None:
        item, receipt = toy.exact("lean")
        mapping = toy.correspondence(item, reviewer="synthetic:reviewer")
        found = conclude(item=item, receipt=receipt, correspondence=mapping)
        self.assertEqual((found["level"], found["transfer"], found["problems"]),
                         ("checked_theorem", "awaiting_review_confirmation", []))
        self.assertIs(found["certifies_implementation"], False)
        codes = {(row["code"], row["subject"]) for row in found["unresolved"]}
        self.assertLessEqual({
            ("review_counts", "host.rs"), ("numbers_mean_the_same", "mathematical_integers/rust"),
            ("caller_respects_domain", "n"), ("caller_establishes_hypothesis", "hypothesis-1"),
            ("artifact_matches_source", "host.rs"), ("not_modeled", "privacy"),
        }, codes)
        self.assertNotIn("inputs_not_recorded", found["gaps"])
        self.assertIn("inputs_not_recorded", conclude()["gaps"])

    def test_missing_pieces_become_obligations(self) -> None:
        item = toy.statement("lean")
        item["hypotheses"][0]["witness"] = None
        found = conclude(item=item, receipt=toy.receipt("lean", item))
        codes = {row["code"] for row in found["unresolved"]}
        self.assertLessEqual({"statement_describes_code", "hypothesis_can_hold"}, codes)
        self.assertNotIn("review_counts", codes)

    def test_checker_bytes_and_every_input_count(self) -> None:
        for tool in toy.TOOLS:
            self.assertEqual(self.exact(tool)["problems"], ["no_correspondence"], tool)
        _, receipt = toy.exact("verus")
        other = {**receipt["toolchain"], "executable": digest("1")}
        self.assertIn("unapproved_checker", self.exact("verus", toolchain=other)["problems"])
        for number, row in enumerate(receipt["inputs"]):
            if row["role"] == "configuration":
                continue
            rest = [one for one in receipt["inputs"] if one is not row]
            for inputs, code in ((rest, "input_not_recorded"), ([*rest, {**row, "digest": digest("2")}], "input_mismatch"),
                                 ([*receipt["inputs"], {**row, "digest": digest("2")}], "input_mismatch")):
                found = self.exact("verus", inputs=inputs)
                self.assertIn(code, found["problems"], (number, row["role"]))
                self.assertEqual(found["level"], "none")
        # A receipt from before the checker's bytes were recorded cannot satisfy a statement that names them.
        item, _ = toy.exact("lean")
        self.assertIn("unapproved_checker", conclude(item=item, receipt=toy.receipt("lean", item))["problems"])
        self.refused("unknown_schema", conclude, item={**item, "schema_version": "9.0.0"})
        self.refused("schema_violation", judge, [item], toy.receipt("lean"), toy.graph(), target=None, **toy.CURRENT)

    def test_portfolio_names_what_nobody_checked(self) -> None:
        graph = toy.graph()
        found = portfolio([self.exact("lean"), self.exact("smt")], graph)
        self.assertEqual(found["certifies"], "nothing")
        levels = {row["node"]: row["level"] for row in found["rules"]}
        self.assertEqual({key for key, level in levels.items() if level == "checked_theorem"},
                         {"toy:spec/range", "toy:spec/rounding"})
        item, receipt = toy.exact("lean")
        item["specification"]["nodes"].pop()  # The rounding rule. Now no statement is about it.
        receipt["statement"] = payload_digest(item)
        less = portfolio([conclude(item=item, receipt=receipt)], graph)
        self.assertEqual({row["node"]: row["level"] for row in less["rules"]},
                         {"toy:spec/range": "checked_theorem", "toy:spec/rounding": "none"})
        file = found["files"][0]
        self.assertEqual((file["path"], file["checked"], file["searched"], file["awaiting_review"]),
                         ("host.rs", ["range"], [], []))
        self.assertIn("privacy", file["nothing_known"])
        self.assertIn("artifact_matches_source", file["open"])
        self.assertEqual({row["level"] for row in portfolio([], graph)["rules"]}, {"none"})
        self.refused("duplicate_id", portfolio, [self.exact(), self.exact()], graph)
        self.refused("conclusion_too_old", portfolio, [{**self.exact(), "schema_version": "1.0.0"}], graph)

    def test_a_result_about_an_older_rule_is_stale_in_the_portfolio(self) -> None:
        item, receipt = toy.exact("lean")
        item["specification"]["nodes"][0]["digest"] = digest("3")
        receipt["statement"] = payload_digest(item)
        found = portfolio([conclude(item=item, receipt=receipt)], toy.graph())
        self.assertEqual({row["node"]: row["level"] for row in found["rules"]}["toy:spec/range"], "stale")

    def test_sealed_portfolio(self) -> None:
        def record(kind, payload):  # type: ignore[no-untyped-def]
            return seal(kind=kind, subject_id="synthetic:formal", payload=payload, purpose="synthetic_test",
                        actor=ACTOR, policy_epoch=0, created_at=NOW)

        graph = toy.graph()
        item, receipt = toy.exact("lean")
        base = record("spec_graph.graph", copy(graph.payload))
        done = seal_conclusion(record("formal.statement", item), record("formal.receipt", receipt), base,
                               **toy.CURRENT, target=toy.target(graph), actor=ACTOR, created_at=NOW)
        sealed = seal_portfolio([done], base, actor=ACTOR, created_at=NOW)
        self.assertEqual(sealed["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.refused("wrong_kind", seal_portfolio, [base], base, actor=ACTOR, created_at=NOW)
        later = seal(kind="spec_graph.graph", subject_id="synthetic:formal", payload=copy(graph.payload), purpose="synthetic_test",
                     actor=ACTOR, policy_epoch=1, created_at=NOW)
        self.refused("conclusion_for_another_graph", seal_portfolio, [done], later, actor=ACTOR, created_at=NOW)


if __name__ == "__main__":
    unittest.main()


class SearchProvenance(ContractTest):
    def test_bad_search_axes_cannot_establish_a_result(self) -> None:
        good = {"variable": "n", "low": -8, "high": 8}
        for scope, code in (
            ([good, good], "invalid_search_scope"),
            ([good | {"low": 9}], "invalid_search_scope"),
            ([good | {"variable": "unrelated"}], "unknown_search_variable"),
            ([good, good | {"variable": "unrelated"}], "unknown_search_variable"),
        ):
            for text in ("unsat", "sat\n((n 7))"):
                with self.subTest(scope=scope, text=text):
                    receipt = toy.receipt("smt", text=text) | {"scope": scope}
                    result = conclude("smt", receipt=receipt)
                    self.assertEqual(result["level"], "none")
                    self.assertIn(code, result["problems"])
                    self.assertNotIn("statement_refuted", result["problems"])

    def test_partial_search_can_be_recorded_but_cannot_supply_a_counterexample(self) -> None:
        statement, receipt = toy.exact("smt")
        statement["domain"].append({"variable": "m", "low": 0, "high": 2, "node": None})
        receipt["statement"] = payload_digest(statement)
        partial = conclude("smt", item=statement, receipt=receipt)
        self.assertEqual(partial["level"], "bounded_search")
        self.assertIn("search_smaller_than_statement", partial["gaps"])
        refuted = receipt | {"result": "refuted"}
        outcome = conclude("smt", item=statement, receipt=refuted)
        self.assertIn("counterexample_not_usable", outcome["problems"])
        self.assertNotIn("statement_refuted", outcome["problems"])
        refuted["scope"] = [*refuted["scope"], {"variable": "m", "low": 0, "high": 2}]
        self.assertIn("statement_refuted", conclude("smt", item=statement, receipt=refuted)["problems"])

    def test_sealed_portfolio_binds_the_named_graph_and_has_stable_order(self) -> None:
        from fzkml_common import reference

        def record(kind, payload, name):
            return seal(kind=kind, subject_id=f"synthetic:scope:{name}", payload=payload,
                        purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW)

        graph = toy.graph()
        base = record("spec_graph.graph", graph.payload, "graph")
        conclusions = []
        for tool in ("smt", "lean"):
            statement, receipt = toy.exact(tool)
            conclusions.append(seal_conclusion(
                record("formal.statement", statement, f"{tool}-statement"),
                record("formal.receipt", receipt, f"{tool}-receipt"), base,
                actor=ACTOR, created_at=NOW, target=toy.target(graph), **toy.CURRENT,
            ))
        def compose(rows):
            return seal_portfolio(rows, base, actor=ACTOR, created_at=NOW)

        self.assertEqual(compose(conclusions), compose(list(reversed(conclusions))))
        mislabeled = seal(kind="formal.conclusion", subject_id="synthetic:scope:mislabeled",
                          payload=conclusions[0]["payload"], purpose="synthetic_test", actor=ACTOR,
                          policy_epoch=0, created_at=NOW, inputs=[reference("receipt", base)])
        self.refused("conclusion_for_another_graph", compose, [mislabeled])

    def test_portfolio_retains_a_refuted_statement_without_inheriting_positive_coverage(self) -> None:
        statement, receipt = toy.exact("smt")
        searched = conclude("smt", item=statement, receipt=receipt)
        failed = conclude("smt", item=statement, receipt=receipt | {"result": "refuted"})
        graph = toy.graph()
        found = portfolio([searched, failed], graph)
        self.assertEqual(found, portfolio([failed, searched], graph))
        self.assertEqual(set(found["conclusions"]), {payload_digest(searched), payload_digest(failed)})
        self.assertEqual({row["level"] for row in found["rules"]}, {"none"})
        self.assertEqual(found["files"][0]["searched"], [])
        self.assertIn("range", found["files"][0]["nothing_known"])
        self.assertIn("statement_refuted", found["files"][0]["open"])
        other, proof = toy.exact("lean")
        still = portfolio([searched, failed, conclude("lean", item=other, receipt=proof)], graph)
        self.assertEqual(still["files"][0]["checked"], ["range"])
