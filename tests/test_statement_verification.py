"""Use real pinned-query metadata and the existing synthetic specialist recipes."""

import json
import unittest
from dataclasses import replace

from domain_reasoning.checkers import code_of
from domain_support import FAMILIES
from engineering_query.demo import CORE, OS, SUM, request
from engineering_support import lines_of, put
from fzkml_common import ContractError, canonical, sha256, verify
from gateway.__main__ import lines
from gateway.statements import Passage, Statement, locate, read_statements
from gateway.verification import RecipeBinding, _code, check_statement, quote_pin, recipe_offers
from support import copy, reseal
from test_gateway_answers import AnswerCase


REVISION = "a" * 40
CITATION = {"repository": CORE, "commit": REVISION, "tree": "b" * 40, "path": "spec.txt",
            "blob": "c" * 40, "span": [1, 1], "symbol": "registered_rule"}
SOURCE = "source:git_blob:" + "d" * 64


def typed(subject, predicate, *, value=None, unit=None, basis=None, assumptions=()):
    return {"subject": subject, "predicate": predicate, "value": value, "unit": unit,
            "basis": basis, "assumptions": list(assumptions)}


def response(claim, text, passage="p1"):
    return json.dumps({"schema_version": "1.1.0", "insufficient": False, "statements": [
        {"claim": claim, "quotes": [{"passage": passage, "text": text}]},
    ]})


def synthetic_quote(text):
    cite = CITATION | {"lines": sha256(text.encode())}
    passage = Passage("p1", cite, SOURCE, ("evidence",), text)
    return locate(passage, text)


class RecipeBoundaries(unittest.TestCase):
    """Each family gets the same ten attacks against the source, typed claim and checked inputs."""

    def test_scoped_support_and_adversarial_changes_per_family(self):
        evidence = {"payload": {"items": []}, "envelope": {"subject": {"digest": "sha256:" + "e" * 64}}}
        for family, cases in FAMILIES.items():
            case = next(row for row in cases() if row.standing == "supported_in_scope" and row.evidence)
            quote = synthetic_quote(f"Host-associated synthetic evidence bundle for {family}.")
            proposal, desk = case.proposal, case.desk
            basis = proposal["envelope"]["digest"]
            assumptions = [row["code"] for row in case.finding()["payload"]["assumptions"]
                           if row["source"] == "checker"]
            binding = RecipeBinding(CORE, REVISION, proposal, desk,
                                    dict.fromkeys(desk.records, quote_pin(quote)), tuple(assumptions))
            subject = {"id": case.subject[0], "evidence_revision": case.subject[1], "repository": CORE,
                       "revision": REVISION}
            claim = typed(subject, case.claim, basis=basis, assumptions=assumptions)
            good = Statement("", (quote,), claim)
            checked, result = check_statement(good, evidence, None, {basis: binding}, desk.now, lambda _: False)
            with self.subTest(family=family, case="baseline"):
                self.assertEqual(result["status"], "deterministic_conclusion")
                self.assertIn(case.claim, checked.text)
                finding = case.finding()
                self.assertEqual(result["finding"], finding["envelope"]["digest"])
                checker_codes = [[row["name"], row["code"]] for row in finding["payload"]["checkers"]]
                checker_codes.append(["domain_reasoning", code_of("domain_reasoning")])
                self.assertEqual(result["checker"], sha256(canonical([_code(), sorted(checker_codes)])))
                offered = recipe_offers({basis: binding}, [quote.passage])
                self.assertEqual(offered, [{"claim": claim, "passages": ["p1"]}])
            attacks = {
                "other_repository": {"subject": subject | {"repository": OS}},
                "old_source_revision": {"subject": subject | {"revision": "0" * 40}},
                "different_checker_revision": {"subject": subject | {"evidence_revision": "another"}},
                "swapped_subject": {"subject": subject | {"id": "different_subject"}},
                "stronger_predicate": {"predicate": "proved_for_all_inputs"},
                "unbound_proposal": {"basis": "sha256:" + "0" * 64},
                "changed_number": {"value": 1},
                "wrong_units": {"unit": "milliseconds"},
                "assumption_swap": {"assumptions": ["stronger_assumption"]},
            }
            inputs = [(label, replace(good, claim=claim | changes), lambda _: False)
                      for label, changes in attacks.items()]
            inputs += [
                ("unrelated_exact_quote", replace(good, quotes=(synthetic_quote("A different cited passage."),)),
                 lambda _: False),
                ("stale_cited_record", replace(good, quotes=(
                    replace(quote, passage=replace(quote.passage, states=("stale",))),)), lambda _: False),
                ("withdrawn_record", good, tuple(desk.records).__contains__),
            ]
            for label, supplied, revoked in inputs:
                with self.subTest(family=family, case=label):
                    checked, result = check_statement(supplied, evidence, None, {basis: binding}, desk.now, revoked)
                    self.assertEqual((checked.text, result["status"]), ("", "insufficient_evidence"))


class TypedAnswers(AnswerCase):
    def setUp(self):
        self.desk()

    def test_verified_definition_and_redacted_replay(self):
        self.signed_in = replace(self.signed_in, typed_statements=True)
        answer = self.ask("definition", SUM)
        payload = verify(answer.record)["payload"]
        self.assertEqual((answer.mode, answer.reason), ("answered", "typed_support_checked"))
        self.assertEqual(payload["schema_version"], "1.1.0")
        self.assertEqual(payload["statements"][0]["support"], "verified_fact")
        self.assertEqual(payload["verification"][0]["reason"], "fact_matches")
        self.assertIn(SUM, answer.statements[0].text)
        stored = canonical(answer.record).decode()
        for private in (CORE, "src/lib.rs", SUM, "checked_sum"):
            self.assertNotIn(private, stored)

    def test_a_real_quote_cannot_verify_an_inverse_assertion(self):
        commit = self.host.commits[CORE, "r1"]
        subject = {"repository": CORE, "revision": commit, "id": SUM, "evidence_revision": None}
        quote = "\n".join(lines_of(self.host.data, "src/lib.rs")[4:7])
        bad = typed(subject, "indexed_definition", value=False)
        answer = self.ask("definition", SUM, "r1", None, response(bad, quote), fallback="retrieval_only")
        self.abstained("statement_contradicted", answer, (2, 1))
        [trace] = answer.record["payload"]["verification"]
        self.assertEqual(trace["status"], "contradicted")

    def test_rule_preserves_exact_bounds_units_and_stage(self):
        query = request(self.host, "specifications", "RANGE", "r1") | {"destination": "local_model"}
        evidence = self.host.engine.ask(self.signed_in.access, query, self.host.now)
        passages = self.host.answerer._passages(evidence["payload"])
        rule = next(passage for passage in passages if passage.citation["symbol"] == "numeric:spec/range")
        cited = rule.citation
        subject = {"repository": CORE, "revision": cited["commit"], "id": cited["symbol"], "evidence_revision": None}
        value = {"low": -8, "high": 8, "stage": "input"}
        claim = typed(subject, "declared_interval", value=value, unit="one")
        for changes, expected in (({}, "typed_support_checked"), ({"unit": "bytes"}, "statement_contradicted"),
                                  ({"value": value | {"low": 8}}, "statement_contradicted"),
                                  ({"value": value | {"stage": "output"}}, "statement_contradicted"),
                                  ({"subject": subject | {"revision": "0" * 40}}, "statement_insufficient")):
            with self.subTest(changes=changes):
                reply = response(claim | changes, rule.text, rule.id)
                answer = self.ask("specifications", "RANGE", "r1", None, reply)
                self.assertEqual(answer.reason, expected)

    def test_versioned_quotes_keep_quotation_and_interpretation_separate(self):
        quote = "pub fn checked_sum(a: u64, b: u64) -> Option<u64> {"
        reply = json.dumps({"schema_version": "1.1.0", "insufficient": False, "statements": [
            {"text": text, "quotes": [{"passage": "p1", "text": quote}]}
            for text in (quote, "This function always succeeds.")
        ]})
        answer = self.ask("definition", SUM, "r1", None, reply)
        self.assertEqual(answer.mode, "answered")
        payload = verify(answer.record)["payload"]
        self.assertEqual(payload["schema_version"], "1.1.0")
        self.assertEqual([row["support"] for row in payload["statements"]],
                         ["quotation", "unverified_interpretation"])
        self.assertEqual(payload["verification"], [])

    def test_provider_cannot_pair_arbitrary_prose_with_typed_support(self):
        reply = json.loads(response(typed({"repository": CORE, "revision": REVISION, "id": SUM,
                                           "evidence_revision": None}, "indexed_definition", value=True),
                                    "This quoted statement exists."))
        reply["statements"][0]["text"] = "The system establishes privacy."
        with self.assertRaisesRegex(ContractError, "^invalid_statements$"):
            read_statements(json.dumps(reply), [])

    def test_core_os_dependency_fact_is_revision_specific(self):
        symbol = "frames_needed"
        query = request(self.host, "dependencies", symbol, "r1") | {"destination": "local_model"}
        evidence = self.host.engine.ask(self.signed_in.access, query, self.host.now)
        pin = next(passage for passage in self.host.answerer._passages(evidence["payload"])
                   if passage.citation["symbol"] == "calc" and "pinned_here" in passage.states)
        subject = {"repository": OS, "revision": pin.citation["commit"], "id": "calc", "evidence_revision": None}
        core_pin = self.host.commits[CORE, "r1"]
        alignment = {"repository": CORE, "revision": core_pin, "alignment": "pinned_here"}
        claim = typed(subject, "dependency_alignment", value=alignment)
        quote = locate(pin, pin.text)
        kwargs = (evidence, self.host.workspace, {}, self.host.now, lambda _: False)
        _, trace = check_statement(Statement("", (quote,), claim), *kwargs, pins={CORE: core_pin})
        self.assertEqual(trace["status"], "verified_fact")
        answer = self.ask("dependencies", symbol, "r1", None, response(claim, pin.text, pin.id))
        self.assertEqual(answer.reason, "typed_support_checked")
        for changes in (
            {"value": "hardware_compatible"}, {"value": alignment | {"alignment": "pinned_elsewhere"}},
            {"value": alignment | {"revision": "0" * 40}}, {"value": True},
            {"unit": "bytes"}, {"predicate": "native_verified"}, {"assumptions": ["released"]},
            {"subject": subject | {"repository": CORE}}, {"subject": subject | {"id": "another_dependency"}},
            {"subject": subject | {"revision": "0" * 40}}, {"basis": "sha256:" + "0" * 64},
        ):
            with self.subTest(changes=changes):
                rendered, trace = check_statement(
                    Statement("", (quote,), claim | changes), *kwargs, pins={CORE: core_pin},
                )
                self.assertEqual(rendered.text, "")
                self.assertIn(trace["status"], ("contradicted", "insufficient_evidence"))

    def test_scoped_recipe_is_rechecked_after_inference(self):
        case = next(row for row in FAMILIES["differential_privacy"]() if row.standing == "supported_in_scope")
        artifact = copy(case.evidence["case"][0])
        artifact["envelope"]["created_at"] = self.host.now
        artifact = reseal(artifact)
        digest = artifact["envelope"]["digest"]
        case = replace(case, evidence={"case": [artifact]})

        def annotate(world):
            source = lines_of(world, "src/lib.rs")
            source.insert(5, f"    // Synthetic observer record: {digest}")
            put(world, "src/lib.rs", source)

        self.desk(annotate)
        query = request(self.host, "definition", SUM, "r1") | {"destination": "local_model"}
        evidence = self.host.engine.ask(self.signed_in.access, query, self.host.now)
        [passage] = self.host.answerer._passages(evidence["payload"])
        proposal = case.proposal
        proposal["envelope"]["created_at"] = self.host.now
        proposal = reseal(proposal)
        basis = proposal["envelope"]["digest"]
        assumptions = tuple(row["code"] for row in case.finding()["payload"]["assumptions"])
        revision = passage.citation["commit"]
        binding = RecipeBinding(CORE, revision, proposal, case.desk,
                                {digest: quote_pin(locate(passage, passage.text))}, assumptions)
        self.signed_in = replace(self.signed_in, typed_statements=True, recipes={basis: binding})
        subject = {"repository": CORE, "revision": revision, "id": case.subject[0],
                   "evidence_revision": case.subject[1]}
        claim = typed(subject, case.claim, basis=basis, assumptions=assumptions)
        reply = response(claim, passage.text)
        answer = self.ask("definition", SUM, "r1", None, reply)
        self.assertEqual(answer.reason, "typed_support_checked")
        trace = answer.record["payload"]["verification"][0]
        self.assertEqual(trace["status"], "deterministic_conclusion")
        self.assertNotIn(digest, canonical(answer.record).decode())

        def withdraw(stage):
            if stage == "render":
                self.host.store.revoke(digest)

        self.host.answerer.watch = withdraw
        answer = self.ask("definition", SUM, "r1", None, reply, fallback="retrieval_only")
        self.assertEqual((answer.mode, answer.reason, answer.passages, answer.statements),
                         ("abstained", "statement_insufficient", (), ()))


class ScopedFacts(unittest.TestCase):
    def test_selected_quote_cannot_hide_a_contradiction_in_the_checked_scope(self):
        quote = synthetic_quote("A definition from the authorised revision.")
        subject = {"id": CITATION["symbol"], "repository": CORE, "revision": REVISION,
                   "evidence_revision": None}
        claim = typed(subject, "indexed_definition", value=True)
        statement = Statement("Untrusted prose.", (quote,), claim)
        item = {"role": "definition", "kind": "function", "source": SOURCE, "subject": subject["id"],
                "status": "active", "notes": [], "citation": dict(quote.passage.citation)}
        conflict = item | {"source": SOURCE + "-second", "status": "contradicted"}
        evidence = {"payload": {"items": [item, conflict]},
                    "envelope": {"subject": {"digest": "sha256:" + "e" * 64}}}

        def check(first, second):
            evidence["payload"]["items"] = [first, second]
            return check_statement(statement, evidence, None, {}, "2030-01-01T00:00:00Z", lambda _: False)

        for flag in ("contradiction_recorded", "claim_contradicted", "pins_disagree", "contradicts"):
            with self.subTest(flag=flag):
                shown, trace = check(item, conflict | {"status": "active", "notes": [flag]})
                self.assertEqual((shown.text, trace["status"]), ("", "contradicted"))
        shown, trace = check(item, conflict)
        self.assertEqual((shown.text, trace["status"]), ("", "contradicted"))
        for unrelated in (
            conflict | {"subject": "another_subject"},
            conflict | {"role": "rule"},
            conflict | {"citation": CITATION | {"commit": "f" * 40}},
            conflict | {"citation": CITATION | {"repository": OS}},
        ):
            with self.subTest(unrelated=unrelated):
                self.assertEqual(check(item, unrelated)[1]["status"], "verified_fact")
        self.assertEqual(check(item | {"status": "stale"}, unrelated)[1]["status"], "insufficient_evidence")

    def test_recipe_cannot_use_an_incomplete_passage_even_with_a_registered_pin(self):
        case = next(row for row in FAMILIES["differential_privacy"]() if row.standing == "supported_in_scope")
        whole = synthetic_quote("The budget is recorded for the complete synthetic run.")
        part = locate(whole.passage, "The budget is recorded")
        proposal, desk = case.proposal, case.desk
        basis = proposal["envelope"]["digest"]
        assumptions = tuple(row["code"] for row in case.finding()["payload"]["assumptions"]
                            if row["source"] == "checker")
        binding = RecipeBinding(CORE, REVISION, proposal, desk,
                                dict.fromkeys(desk.records, quote_pin(part)), assumptions)
        subject = {"id": case.subject[0], "evidence_revision": case.subject[1], "repository": CORE,
                   "revision": REVISION}
        evidence = {"payload": {"items": []}, "envelope": {"subject": {"digest": "sha256:" + "e" * 64}}}
        statement = Statement("Untrusted prose.", (part,), typed(subject, case.claim, basis=basis,
                                                                 assumptions=assumptions))
        checked, trace = check_statement(statement, evidence, None, {basis: binding}, desk.now, lambda _: False)
        self.assertEqual((checked.text, trace["status"]), ("", "insufficient_evidence"))
        self.assertEqual(recipe_offers({basis: binding}, [whole.passage]), [])
