"""Claim graph: scope, cycles, contradictions, staleness and review."""

import json
from typing import Any

import literature_support
from claim_support import AUTHOR, OTHER, about, chain, claim, item, review, run, sealed
from support import ACTOR, ContractTest, copy
from trust_support import LATER, T0, T1, T2, World

from claim_graph import METHODS, PROPERTIES, Graph, accept, assess, edge, gap
from claim_graph.core import load_core
from claim_graph.papers import load_papers
from fzkml_common import seal, sha256
from literature import Catalogue

TOP = "synthetic:claim"


def built(nodes: list[Any], *links: tuple[str, Any, Any]) -> Graph:
    return Graph(nodes, [edge(*link) for link in links])


class ScopeTest(ContractTest):
    def test_each_dimension_must_match(self) -> None:
        for field, value in (
            ("subject", "synthetic:other"), ("revision", "r2"), ("predicate", "fast"), ("property", "privacy"),
        ):
            self.assertEqual(gap("test", {**about(), field: value}, about()), f"{field}_mismatch")
        self.assertIsNone(gap("test", about(), about()))

    def test_a_passing_test_never_shows_privacy_or_security(self) -> None:
        for name in ("privacy", "security"):
            wide = about(name, "forall", x=None)
            self.assertEqual(gap("test", about(), wide), "property_mismatch")
            # Relabelling the run does not help: the method itself cannot show this.
            for method in ("test", "exhaustive_test", "measurement", "specification", "statement"):
                self.assertEqual(gap(method, about(name), about(name)), "method_insufficient")

    def test_statements_support_nothing(self) -> None:
        for name in PROPERTIES:
            self.assertEqual(gap("statement", about(name), about(name)), "method_insufficient")
        self.assertEqual(METHODS["statement"], frozenset())

    def test_cases_do_not_make_a_general_claim(self) -> None:
        wide = about(quantifier="forall", x=None)
        self.assertEqual(gap("test", about(), wide), "quantifier_exceeds_evidence")
        self.assertEqual(gap("test", about(quantifier="forall"), about(quantifier="forall")),
                         "quantifier_exceeds_evidence")
        self.assertIsNone(gap("exhaustive_test", about(quantifier="forall"), about(quantifier="forall")))
        self.assertEqual(gap("exhaustive_test", wide, wide), "parameter_not_covered")
        self.assertIsNone(gap("formal_proof", wide, wide))
        self.assertEqual(gap("formal_proof", about(quantifier="forall"), wide), "parameter_not_covered")

    def test_parameters(self) -> None:
        self.assertEqual(gap("test", about(x=[1]), about(x=[1, 2])), "parameter_not_covered")
        self.assertIsNone(gap("test", about(x=[1, 2, 3]), about(x=[1, 2])))
        self.assertEqual(gap("test", about(x=[1], y=[0]), about(x=[1])), "condition_dropped")
        self.assertEqual(gap("test", about(x=[1]), about(x=[1], y=[0])), "parameter_not_covered")
        self.assertEqual(gap("test", about(x=["1"]), about(x=[1])), "parameter_not_covered")

    def test_exists(self) -> None:
        some = about(quantifier="exists", x=[1, 2])
        self.assertIsNone(gap("test", about(x=[2]), some))
        self.assertEqual(gap("test", about(x=[3]), some), "parameter_not_covered")
        self.assertEqual(gap("test", some, about(x=[1, 2])), "quantifier_exceeds_evidence")


class GraphTest(ContractTest):
    def test_order_does_not_matter(self) -> None:
        graph = chain()
        other = Graph(reversed(list(graph.nodes.values())), list(reversed(graph.edges)) + graph.edges[:2])
        self.assertEqual(graph.payload, other.payload)
        self.assertEqual(assess(graph, TOP, T1), assess(other, TOP, T1))

    def test_misfits_are_refused(self) -> None:
        top, seen = claim(), run()
        self.refused("duplicate_node", built, [top, top])
        self.refused("unknown_node", built, [top], ("supports", seen, top))
        self.refused("edge_shape", built, [top, seen], ("supports", top, seen))
        self.refused("edge_shape", built, [top], ("supports", top, top))
        self.refused("edge_shape", built, [top, item("a", "assumption")],
                     ("supports", item("a", "assumption"), top))
        self.refused("node_shape", built, [item("p", "research_source", method="test", scope=about())])
        self.refused("node_shape", built, [run(method="statement")])
        self.refused("node_shape", built, [item("i", "implementation", outcome="PASS")])
        self.refused("node_shape", built, [item("p", "proposition")])
        self.refused("schema_violation", built, [item("x", "independent_review")])

    def test_dependents(self) -> None:
        reached = chain().dependents(["synthetic:spec"])
        self.assertEqual(reached, {f"synthetic:{name}" for name in ("spec", "code", "run", "claim")})


class AssessTest(ContractTest):
    def test_full_chain(self) -> None:
        found = assess(chain(), TOP, T1, controller=str)
        self.assertEqual((found.stated, found.observed, found.reproduced, found.supported), (True,) * 4)
        self.assertEqual(found.conditions, ["synthetic:no-overflow"])
        self.assertEqual(found.limitations, ["Two inputs only."])
        self.assertEqual([step["from"] for step in found.trace], ["synthetic:run"])

    def test_reproduction_needs_another_controller(self) -> None:
        self.assertFalse(assess(chain(), TOP, T1).reproduced)
        self.assertFalse(assess(chain(), TOP, T1, controller=lambda author: "one-person").reproduced)

    def test_a_cycle_cannot_support_itself(self) -> None:
        a, b, c = claim("a"), claim("b"), claim("c")
        ring = [("supports", a, b), ("supports", b, c), ("supports", c, a)]
        for name in "abc":
            found = assess(built([a, b, c], *ring), f"synthetic:{name}", T1)
            self.assertFalse(found.supported)
            self.assertEqual(found.reasons, ["support_not_grounded"])
        # The same ring stands once evidence from outside reaches it.
        seen = run()
        self.assertTrue(assess(built([a, b, c, seen], *ring, ("supports", seen, a)), "synthetic:c", T1).supported)

    def test_a_dependency_cycle_is_never_live(self) -> None:
        top, seen, code = claim(), run(), item("code", "implementation")
        graph = built([top, seen, code], ("supports", seen, top), ("depends_on", seen, code),
                      ("depends_on", code, seen))
        self.assertEqual(assess(graph, TOP, T1).reasons, ["dependency_not_live"])

    def test_claim_over_a_dependency_cycle(self) -> None:
        top, seen, a, b = claim(), run(), item("a", "assumption"), item("b", "assumption")
        graph = built([top, seen, a, b], ("supports", seen, top), ("depends_on", top, a),
                      ("depends_on", a, b), ("depends_on", b, a))
        self.assertEqual(assess(graph, TOP, T1).reasons, ["dependency_not_live"])

    def test_evidence_that_depends_on_its_own_claim(self) -> None:
        top, seen = claim(), run()
        graph = built([top, seen], ("supports", seen, top), ("depends_on", seen, top), ("depends_on", top, seen))
        self.assertFalse(assess(graph, TOP, T1).supported)

    def test_conflicting_receipt(self) -> None:
        top, good, bad = claim(), run(), run("bad", outcome="FAIL")
        found = assess(built([top, good, bad], ("supports", good, top), ("supports", bad, top)), TOP, T1)
        self.assertFalse(found.supported)
        self.assertEqual(found.reasons, ["conflicting_evidence"])
        # Minimal: one edge against, one for.
        self.assertEqual([(s["from"], s["finding"]) for s in found.trace],
                         [("synthetic:bad", "contradicts"), ("synthetic:run", "would_count")])

    def test_conflict_spreads_to_what_relies_on_it(self) -> None:
        low, top, seen = claim("low"), claim(), run()
        bad = run("bad", outcome="FAIL")
        links = [("supports", seen, low), ("supports", low, top)]
        self.assertTrue(assess(built([low, top, seen], *links), TOP, T1).supported)
        found = assess(built([low, top, seen, bad], *links, ("contradicts", bad, low)), TOP, T1)
        self.assertEqual((found.supported, found.reasons), (False, ["conflicting_evidence"]))

    def test_claims_that_contradict_each_other(self) -> None:
        a, b, one, two = claim("a"), claim("b"), run("one"), run("two")
        graph = built([a, b, one, two], ("supports", one, a), ("supports", two, b),
                      ("contradicts", a, b), ("contradicts", b, a))
        for name in ("synthetic:a", "synthetic:b"):
            self.assertEqual(assess(graph, name, T1).reasons, ["conflicting_evidence"])

    def test_an_unsupported_objection_is_not_a_contradiction(self) -> None:
        top, seen, bare = claim(), run(), claim("bare")
        paper = item("paper", "research_source", method="statement", scope=about())
        links = [("supports", seen, top), ("contradicts", bare, top)]
        self.assertTrue(assess(built([top, seen, bare], *links), TOP, T1).supported)
        spoken = built([top, seen, bare, paper], *links, ("supports", paper, bare))
        self.assertEqual(assess(spoken, TOP, T1).reasons, ["conflicting_evidence"])

    def test_irrelevant_support_cannot_ground_an_objection(self) -> None:
        top, seen, bare, other = claim(), run(), claim("bare"), claim("other")
        for cited in (
            run("older", of=about() | {"revision": "r2"}),
            run("failed", of=about(x=[3]), outcome="FAIL"),
            item("paper", "research_source", method="statement", scope=about(x=[3])),
            other,
        ):
            links = [("supports", seen, top), ("contradicts", bare, top), ("supports", cited, bare)]
            if cited is other:
                links.append(("supports", bare, other))
            with self.subTest(cited=cited["id"]):
                result = assess(built([top, seen, bare, cited], *links), TOP, T1)
                self.assertTrue(result.supported)
                self.assertNotIn("conflicting_evidence", result.reasons)

    def test_violated_assumption(self) -> None:
        graph = chain()
        found = run("overflow", outcome="FAIL")
        extra = edge("contradicts", found, graph.nodes["synthetic:no-overflow"])
        result = assess(Graph([*graph.nodes.values(), found], [*graph.edges, extra]), TOP, T1)
        self.assertEqual((result.supported, result.reasons), (False, ["conflicting_evidence"]))

    def test_dropped_assumption(self) -> None:
        low, top, seen, limit = claim("low"), claim(), run(), item("limit", "assumption")
        links = [("supports", seen, low), ("supports", low, top), ("depends_on", low, limit)]
        nodes = [low, top, seen, limit]
        self.assertEqual(assess(built(nodes, *links), TOP, T1).reasons, ["assumption_dropped"])
        self.assertTrue(assess(built(nodes, *links, ("depends_on", top, limit)), TOP, T1).supported)

    def test_stale_dependency(self) -> None:
        graph = chain()
        nodes = copy(list(graph.nodes.values()))
        for entry in nodes:
            if entry["id"] == "synthetic:spec":
                entry["digest"] = sha256(b"edited since")
        found = assess(Graph(nodes, graph.edges), TOP, T1)
        self.assertFalse(found.supported or found.observed)
        self.assertEqual(found.reasons, ["dependency_not_live", "stale_dependency"])
        self.assertEqual([(s["from"], s["to"]) for s in found.trace],
                         [("synthetic:run", TOP), ("synthetic:code", "synthetic:spec")])

    def test_stale_support(self) -> None:
        old, seen = claim(), run()
        new = claim(limitations=["Reworded."])
        new["digest"] = sha256(b"reworded")
        graph = Graph([new, seen], [edge("supports", seen, old)])
        self.assertEqual(assess(graph, TOP, T1).reasons, ["stale_dependency"])

    def test_each_node_can_bring_the_claim_down(self) -> None:
        graph = chain()
        for name in ("no-overflow", "spec", "code", "cases", "run", "claim"):
            key = f"synthetic:{name}"
            digest = graph.nodes[key]["digest"]
            self.assertFalse(assess(graph, TOP, T1, lambda item, d=digest: item == d).supported, name)
            for change in ({"state": "withdrawn"}, {"expires_at": T1}):
                nodes = [{**n, **change} if n["id"] == key else n for n in graph.nodes.values()]
                self.assertFalse(assess(Graph(nodes, graph.edges), TOP, T1).supported, name)
        self.assertFalse(assess(graph, TOP, T1, lambda item: item == AUTHOR).supported)

    def test_expiry_is_the_earliest(self) -> None:
        graph = chain()
        nodes = [{**n, "expires_at": T2 if n["id"] == "synthetic:code" else LATER} for n in graph.nodes.values()]
        self.assertEqual(assess(Graph(nodes, graph.edges), TOP, T1).expires_at, T2)

    def test_superseded(self) -> None:
        old, new, seen = claim(), claim("newer"), run()
        found = assess(built([old, new, seen], ("supports", seen, old), ("supersedes", new, old)), TOP, T1)
        self.assertEqual(found.reasons, ["superseded"])
        self.assertEqual(found.trace[0]["from"], "synthetic:newer")

    def test_failed_rerun_contests_the_claim(self) -> None:
        top, seen, other = claim(), run(), run("second")
        bad = item("rerun", "reproduction", author=OTHER, method="test", outcome="FAIL", scope=about())
        parts = [("supports", seen, top), ("reproduces", bad, seen)]
        found = assess(built([top, seen, bad], *parts), TOP, T1)
        self.assertEqual((found.supported, found.reasons), (False, ["conflicting_evidence"]))
        self.assertIn(bad["id"], {step["from"] for step in found.trace})
        # Another run that passed does not outvote it.
        both = built([top, seen, bad, other], *parts, ("supports", other, top))
        self.assertFalse(assess(both, TOP, T1).supported)
        for gone in ({"state": "withdrawn"}, {"outcome": None}):
            graph = built([top, seen, {**bad, **gone}], *parts)
            self.assertTrue(assess(graph, TOP, T1).supported)

    def test_a_failure_is_not_silenced_by_something_that_does_not_stand(self) -> None:
        top, seen, fail = claim(), run(), run("fail", outcome="FAIL")

        def supported(new: Any, *more: Any, stale: bool = False, against: str = "contradicts") -> bool:
            edges = [edge("supports", seen, top), edge(against, fail, top), edge("supersedes", new, fail), *more]
            if stale:
                edges[2]["from_digest"] = sha256(b"earlier")
            extra = [n for n in (item("newest", "observation", method="test", outcome="PASS", scope=about()),)
                     if any(n["id"] in (e["from"], e["to"]) for e in more)]
            return assess(Graph([top, seen, fail, new, *extra], edges), TOP, T1).supported

        good = run("new")
        for against in ("contradicts", "supports"):
            self.assertTrue(supported(good, against=against))
            self.assertFalse(supported(good, stale=True, against=against))
            for gone in ({"state": "withdrawn"}, {"expires_at": T1}, {"outcome": "FAIL"}, {"outcome": None}):
                self.assertFalse(supported({**good, **gone}, against=against), gone)
        # A ring of replacements has no newest member, a chain has.
        self.assertFalse(supported(good, edge("supersedes", fail, good)))
        self.assertTrue(supported(good, edge("supersedes", run("newest"), good)))

    def test_replaced_support_does_not_come_back(self) -> None:
        top, old, new = claim(), run("old"), run("new", state="withdrawn")
        graph = built([top, old, new], ("supports", old, top), ("supersedes", new, old))
        self.assertEqual(assess(graph, TOP, T1).reasons, ["superseded"])

    def test_narrower_run_is_observed_but_does_not_support(self) -> None:
        top, seen = claim(of=about(quantifier="forall", x=None)), run()
        found = assess(built([top, seen], ("supports", seen, top)), TOP, T1)
        self.assertEqual((found.observed, found.supported), (True, False))
        self.assertEqual(found.reasons, ["quantifier_exceeds_evidence"])

    def test_nothing_and_not_executed(self) -> None:
        self.assertEqual(assess(built([claim()]), TOP, T1).reasons, ["evidence_missing"])
        top, seen = claim(), run(outcome=None)
        found = assess(built([top, seen], ("supports", seen, top)), TOP, T1)
        self.assertEqual((found.reasons, found.observed), (["not_executed"], False))
        self.refused("unknown_claim", assess, chain(), "synthetic:run", T1)


class AcceptTest(ContractTest):
    def setUp(self) -> None:
        self.world = World()
        self.addCleanup(self.world.close)
        self.graph = chain()

    def decide(self, *reviews: Any, graph: Graph | None = None, now: str = T1) -> tuple[str, list[str]]:
        used = graph or self.graph
        record = accept(used, TOP, reviews=reviews, authority=self.world.authority, now=now,
                        record=sealed(used), actor=ACTOR)
        self.last = record
        return record["envelope"]["decision"]["outcome"], record["envelope"]["decision"]["reasons"]

    def review(self, by: str = "reviewer", graph: Graph | None = None, **more: Any) -> Any:
        return review(self.world, assess(graph or self.graph, TOP, T1), by, **more)

    def test_support_alone_is_not_acceptance(self) -> None:
        self.assertEqual(self.decide(), ("NO_DECISION", ["review_missing"]))
        self.assertTrue(self.last["payload"]["supported"] and self.last["payload"]["reproduced"])
        self.assertFalse(self.last["payload"]["reviewed"])

    def test_independent_review_accepts_the_exact_basis(self) -> None:
        self.assertEqual(self.decide(self.review(expires_at=T2)), ("PASS", ["supported_and_reviewed"]))
        self.assertEqual(self.last["payload"]["expires_at"], T2)

    def test_decision_names_everything_it_rests_on(self) -> None:
        self.decide(self.review())
        body = self.last["payload"]
        self.assertIn("reviewer:one", body["people"])
        self.assertLessEqual({node["author"] for node in self.graph.nodes.values() if node["digest"] in body["evidence"]},
                             set(body["people"]))
        self.assertIn(self.graph.nodes["synthetic:run"]["digest"], body["evidence"])

    def test_reviewer_rules(self) -> None:
        self.assertEqual(self.decide(self.review("same_author"))[1], ["reviewer_not_independent"])
        self.assertEqual(self.decide(self.review(outcome="FAIL"))[1], ["review_not_passed"])
        self.assertEqual(self.decide(self.review(expires_at=T1))[1], ["review_expired"])
        self.assertEqual(self.decide(self.review(), self.review(outcome="FAIL")),
                         ("NO_DECISION", ["review_not_passed"]))
        self.world.store.revoke("reviewer:one")
        self.assertEqual(self.decide(self.review())[1], ["revoked"])

    def test_unknown_author_blocks(self) -> None:
        nodes = [{**n, "author": "worker:nobody"} if n["id"] == "synthetic:code" else n
                 for n in self.graph.nodes.values()]
        graph = Graph(nodes, self.graph.edges)
        self.assertEqual(self.decide(self.review(graph=graph), graph=graph)[1], ["unknown_principal"])

    def test_any_change_voids_the_review(self) -> None:
        old = self.review()
        late = run("late", author=OTHER, outcome=None)
        graph = Graph([*self.graph.nodes.values(), late],
                      [*self.graph.edges, edge("contradicts", late, self.graph.nodes[TOP])])
        self.assertEqual(self.decide(old, graph=graph)[1], ["conflicting_evidence"])
        # An objection that carries no weight yet still changes what the reviewer signed.
        bare = claim("bare", author=OTHER)
        graph = Graph([*self.graph.nodes.values(), bare],
                      [*self.graph.edges, edge("contradicts", bare, self.graph.nodes[TOP])])
        self.assertTrue(assess(graph, TOP, T1).supported)
        self.assertEqual(self.decide(old, graph=graph)[1], ["review_mismatch"])
        nodes = [{**n, "limitations": ["Narrower than thought."]} if n["id"] == "synthetic:run" else n
                 for n in self.graph.nodes.values()]
        self.assertEqual(self.decide(old, graph=Graph(nodes, self.graph.edges))[1], ["review_mismatch"])

    def test_review_does_not_repair_missing_support(self) -> None:
        self.world.store.revoke(self.graph.nodes["synthetic:run"]["digest"])
        self.assertEqual(self.decide(self.review()), ("NO_DECISION", ["evidence_withdrawn"]))

    def test_a_new_decision_replaces_the_old_one(self) -> None:
        self.decide(self.review())
        first = self.last
        later = accept(self.graph, TOP, reviews=[], authority=self.world.authority, now=T2,
                       record=sealed(self.graph), actor=ACTOR, previous=first)
        self.world.ledger.append(first)
        self.world.ledger.append(later)
        self.refused("stale_revision", self.world.ledger.require_current, first)

    def test_graph_record_must_be_this_graph(self) -> None:
        other = sealed(built([claim()]))
        self.refused("graph_mismatch", accept, self.graph, TOP, reviews=[], authority=self.world.authority,
                     now=T1, record=other, actor=ACTOR)


def core_files(**changes: Any) -> dict[str, bytes]:
    """The shape of Core's files with invented content."""
    spec, code, test = b"synthetic spec", b"synthetic code", b"synthetic test"
    sha = {name: sha256(data)[7:] for name, data in (("spec", spec), ("code", code), ("test", test))}
    entry = {
        "id": "SYN-1", "kind": changes.get("kind", "implementation-relation"), "statement": "Synthetic.",
        "source": {"edition": "E1", "chapter": 1, "section": "s1", "equation": "e1", "version": "text-1"},
        "assumptions": ["Inputs are small."], "limitations": ["Synthetic."], "responsible_issue": 1,
        "evidence_ids": ["spec-1", "test-1"], "independent_review": {"artifact_ids": []},
    }
    trace = {
        "records": [{"claim_id": "SYN-1", "specification": {"path": "spec.md", "sha256": sha["spec"]},
                     "implementation": [{"path": "code.py", "sha256": changes.get("code", sha["code"])}]}],
        "evidence": [{"evidence_id": "test-1", "sha256": changes.get("test", sha["test"]),
                      "execution": changes.get("execution", {"outcome": "successful"})}],
    }
    registry = {"claims": [entry], "evidence": [
        {"id": "spec-1", "kind": "specification", "path": "spec.md", "scope": "Defines only."},
        {"id": "test-1", "kind": "unit-test", "path": "test.py::test_a", "scope": "One case."},
    ]}
    closure = {"main_revision": "c0", "issues": [{"issue": 1, "state": "awaiting-independent-review"}]}
    files = {
        "claims/registry.json": registry, "claims/traceability-v1.json": trace,
        "governance/closure-ledger-v1.json": closure,
    }
    return {**{path: json.dumps(value).encode() for path, value in files.items()},
            "spec.md": spec, "code.py": code, "test.py": test}


class CoreTest(ContractTest):
    def load(self, **changes: Any) -> Any:
        return load_core("c1", core_files(**changes).__getitem__)

    def test_a_tested_claim_is_observed_only(self) -> None:
        graph, account = self.load()
        found = assess(graph, "SYN-1", T1)
        self.assertEqual((found.stated, found.observed, found.supported), (True, True, False))
        self.assertEqual(found.reasons, ["method_insufficient", "quantifier_exceeds_evidence"])
        self.assertEqual((account["closure_is_current"], account["reviews_recorded"]), (False, 0))
        self.assertEqual(account["issue_states"], {"SYN-1": "awaiting-independent-review"})

    def test_a_definition_is_supported_by_its_specification(self) -> None:
        self.assertTrue(assess(self.load(kind="definition")[0], "SYN-1", T1).supported)

    def test_edited_or_unexecuted_evidence_is_not_an_observation(self) -> None:
        for changes in ({"code": "0" * 64}, {"test": "0" * 64}, {"execution": None}):
            self.assertFalse(assess(self.load(**changes)[0], "SYN-1", T1).observed, changes)

    def test_missing_file_and_bad_input(self) -> None:
        files = core_files()
        del files["test.py"]
        graph, account = load_core("c1", files.__getitem__)
        self.assertEqual(account["missing_files"], ["test.py"])
        self.assertFalse(assess(graph, "SYN-1", T1).observed)
        self.refused("unreadable_claim_file", load_core, "c1", lambda path: b'{"a":1,"a":2}')
        self.assertTrue(seal(kind="claim.graph", subject_id="synthetic:core", payload=graph.payload,
                             purpose="evidence", actor=ACTOR, policy_epoch=0, created_at=T0))


class PaperTest(ContractTest):
    """What a paper says, what code is said to do, and what was seen, in one graph."""

    def graph(self, body: Any, *more: Any, links: tuple[Any, ...] = ()) -> Graph:
        nodes, edges = load_papers(Catalogue(body), literature_support.read, recorded_by=AUTHOR)
        known = {row["id"]: row for row in [*nodes, *more]}
        return Graph(known.values(), [*edges, *(edge(kind, known[a], known[b]) for kind, a, b in links)])

    def body(self, *links: Any) -> Any:
        return literature_support.landscape() | {"links": list(links)}

    def linked(self, field: str = "secure_aggregation", **more: Any) -> Any:
        return literature_support.link(version=f"version:{field}", result="main", comparisons=[], **more)

    def test_a_paper_is_stated_and_no_more(self) -> None:
        graph = self.graph(self.body())
        for field in literature_support.FIELDS:
            with self.subTest(field):
                found = assess(graph, f"result:version:{field}:main", T1)
                self.assertEqual((found.stated, found.observed, found.reproduced, found.supported),
                                 (True, False, False, False))
        kinds = {key: row["scope"]["property"] for key, row in graph.nodes.items() if key.startswith("result:")}
        self.assertEqual(kinds["result:version:privacy_accounting:main"], "privacy")
        self.assertEqual(kinds["result:version:reproducible_experiments:main"], "empirical")
        self.assertEqual(kinds["result:version:formal_verification:main"], "mathematical")

    def test_a_timing_of_proofs_is_not_about_security(self) -> None:
        body = self.body()
        body["versions"][1]["results"][0]["nature"] = "measurement"
        graph = self.graph(body)
        self.assertEqual(graph.nodes["result:version:zero_knowledge_proofs:main"]["scope"]["property"], "empirical")

    def test_a_test_supports_the_assertion_about_code_and_not_the_theorem(self) -> None:
        body = self.body(self.linked())
        of = self.graph(body).nodes["assertion:link:noise"]["scope"]
        result = "result:version:secure_aggregation:main"
        theorem = self.graph(body).nodes[result]["scope"]
        proof = item("proof", "observation", method="formal_proof", outcome="PASS", scope=of)
        test = item("test", "observation", method="test", outcome="PASS", scope=theorem)
        graph = self.graph(body, proof, test, links=(
            ("supports", "synthetic:proof", "assertion:link:noise"), ("supports", "synthetic:test", result)))
        self.assertTrue(assess(graph, "assertion:link:noise", T1).supported)
        found = assess(graph, result, T1)
        self.assertEqual((found.supported, found.reasons), (False, ["method_insufficient"]))

    def test_withdrawal_reaches_what_relies_on_it(self) -> None:
        body = self.body(self.linked("privacy_accounting"))
        body["notices"] = [literature_support.notice(target="version:cryptographic_assumptions")]
        graph = self.graph(body)
        for field in ("cryptographic_assumptions", "secure_aggregation", "privacy_accounting"):
            self.assertFalse(assess(graph, f"result:version:{field}:main", T1).stated, field)
        self.assertTrue(assess(graph, "result:version:zero_knowledge_proofs:main", T1).stated)

    def test_dispute(self) -> None:
        body = self.body()
        body["versions"][7]["cites"] = [
            {"version": "version:zero_knowledge_proofs", "result": "main", "use": "disputes"}]
        found = assess(self.graph(body), "result:version:zero_knowledge_proofs:main", T1)
        self.assertEqual(found.reasons, ["conflicting_evidence"])

    def test_code_that_breaks_an_assumption_or_moved(self) -> None:
        body = self.body(self.linked())
        source = next(row for row in body["versions"] if row["id"] == "version:secure_aggregation")
        source["assumptions"] = literature_support.version("version:x")["assumptions"]
        source["results"][0]["assumptions"] = ["real_noise"]
        self.assertEqual(self.graph(body).nodes["assertion:link:noise"]["limitations"],
                         ["unknown: Noise is a real-valued Gaussian."])
        found = assess(self.graph(body), "assertion:link:noise", T1)
        self.assertEqual((found.reasons, found.conditions),
                         (["evidence_missing"], ["assumption:version:secure_aggregation:real_noise"]))
        body["links"][0]["comparisons"] = [literature_support.check("real_noise", "violated")]
        self.assertEqual(assess(self.graph(body), "assertion:link:noise", T1).reasons, ["conflicting_evidence"])
        body = self.body(self.linked(implementation=literature_support.place() | {"blob": "0" * 40}))
        self.assertEqual(assess(self.graph(body), "assertion:link:noise", T1).reasons, ["evidence_withdrawn"])

    def test_older_catalogue(self) -> None:
        self.refused("nature_not_recorded", self.graph, literature_support.payload())


class ScopedFailures(ContractTest):
    def test_failed_observation_needs_an_applicable_counterexample(self) -> None:
        top, good = claim(), run()
        scope = about()
        samples = {
            "in_range": (about(x=[1]), {}, True),
            "different_subject": (scope | {"subject": "synthetic:other"}, {}, False),
            "different_revision": (scope | {"revision": "r0"}, {}, False),
            "different_predicate": (scope | {"predicate": "other_property"}, {}, False),
            "different_property": (about("conformance"), {}, False),
            "disjoint_inputs": (about(x=[9]), {}, False),
            "failure_not_localized": (about(x=[1, 9]), {}, False),
            "unknown_input_range": (about(x=None), {}, False),
            "added_condition": (about(x=[1], mode=["other"]), {}, False),
            "method_cannot_measure_it": (scope, {"method": "measurement"}, False),
            "expired": (scope, {"expires_at": T1}, False),
            "withdrawn": (scope, {"state": "withdrawn"}, False),
        }
        for label, (shown, extra, conflicts) in samples.items():
            with self.subTest(label=label):
                bad = run("bad", shown, outcome="FAIL", **extra)
                graph = built([top, good, bad], ("supports", good, top), ("supports", bad, top))
                found = assess(graph, TOP, T1)
                self.assertEqual(found.supported, not conflicts)
                self.assertEqual("conflicting_evidence" in found.reasons, conflicts)

    def test_a_failure_under_an_extra_assumption_cannot_rebut_an_unconditional_claim(self) -> None:
        top, good, bad = claim(), run(), run("bad", outcome="FAIL")
        assumption = item("special_mode", "assumption")
        links = (("supports", good, top), ("supports", bad, top), ("depends_on", bad, assumption))
        nodes = [top, good, bad, assumption]
        self.assertTrue(assess(built(nodes, *links), TOP, T1).supported)
        both = built(nodes, *links, ("depends_on", top, assumption))
        self.assertEqual(assess(both, TOP, T1).reasons, ["conflicting_evidence"])

    def test_a_single_case_refutes_a_universal_claim_but_not_an_existence_claim(self) -> None:
        failed = run("one", about(x=[1]), outcome="FAIL")
        choices = [
            ("forall", run("whole", about(quantifier="forall"), method="exhaustive_test"), True),
            ("exists", run("witness", about(x=[2])), False),
        ]
        for quantifier, good, conflicts in choices:
            with self.subTest(quantifier=quantifier):
                top = claim(of=about(quantifier=quantifier))
                found = assess(built([top, good, failed], ("supports", good, top), ("supports", failed, top)),
                               TOP, T1)
                self.assertEqual("conflicting_evidence" in found.reasons, conflicts)
        top, good = claim(of=about(quantifier="exists")), run("witness", about(x=[2]))
        exhaustive = run("whole", about(quantifier="forall"), method="exhaustive_test", outcome="FAIL")
        found = assess(built([top, good, exhaustive], ("supports", good, top), ("supports", exhaustive, top)),
                       TOP, T1)
        self.assertEqual(found.reasons, ["conflicting_evidence"])

    def test_failed_rerun_cannot_propagate_across_revision_or_checker(self) -> None:
        top, good = claim(), run()
        for scope, method, conflicts in (
            (about(), "test", True),
            (about(x=[7]), "test", False),
            (about() | {"revision": "other"}, "test", False),
            (about(), "formal_proof", False),
        ):
            with self.subTest(scope=scope, method=method):
                rerun = item("rerun", "reproduction", method=method, scope=scope, outcome="FAIL")
                graph = built([top, good, rerun], ("supports", good, top), ("reproduces", rerun, good))
                self.assertEqual(assess(graph, TOP, T1).supported, not conflicts)

    def test_an_out_of_scope_replacement_cannot_silence_a_failure(self) -> None:
        top, good, bad = claim(), run(), run("bad", outcome="FAIL")
        for shown, method, resolves in (
            (about(), "test", True),
            (about(x=[1]), "test", False),
            (about() | {"revision": "new"}, "test", False),
            (about(), "analysis", False),
        ):
            with self.subTest(shown=shown, method=method):
                replacement = run("new", shown, method=method)
                graph = built([top, good, bad, replacement], ("supports", good, top),
                              ("supports", bad, top), ("supersedes", replacement, bad))
                self.assertEqual(assess(graph, TOP, T1).supported, resolves)
