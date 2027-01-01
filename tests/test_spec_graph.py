"""Specification graph: links, contradictions, staleness and explicit unknowns (#14)."""

from dataclasses import replace

from support import ACTOR, NOW, ContractTest, copy
from toy_spec import CONTRACT, FILES, OBLIGATIONS, REPO, rules, source

from fzkml_common import seal
from repo_index import MemorySource
from repo_index import build as build_index
from spec_graph import Graph, build, carry, changes, impact, seal_trace, symbols_at
from spec_graph import Contract, Obligation, Rule, core

ROUNDING, RANGE = "toy:spec/rounding", "toy:spec/range"


def graph(**changed: str) -> Graph:
    return build(source(**changed), [CONTRACT], rules(), OBLIGATIONS)


def slots(view: Graph, node: str = ROUNDING) -> dict[str, str]:
    return {slot: status for slot, status, _ in view.trace(node).slots}


class Trace(ContractTest):
    def test_boundary_from_normative_bytes_to_two_implementations(self) -> None:
        view = graph()
        trace = view.trace(ROUNDING)
        self.assertEqual(trace.status, "linked")
        places = {
            view.nodes[key]["cite"]["path"] for _, _, nodes in trace.slots for key in nodes
        }
        self.assertEqual(places, {"reference.py", "host.rs", "circuit.rs", "test.rs"})
        cite = view.nodes[ROUNDING]["cite"]
        self.assertEqual((cite["path"], cite["start"]), ("spec.json", 3))

    def test_missing_implementation_is_unknown(self) -> None:
        view = graph(host_rs="")
        self.assertEqual(slots(view)["implementation"], "unknown")
        self.assertEqual(view.trace(ROUNDING).status, "unknown")
        self.assertIn(("toy:host/rounding", "not_found"), view.uncovered()["unknowns"])

    def test_ambiguous_and_unrecognized_text_is_unknown(self) -> None:
        twice = graph(host_rs=FILES["host.rs"] + "// ties_to_even\n")
        self.assertIn(("toy:host/rounding", "ambiguous"), twice.uncovered()["unknowns"])
        odd = graph(host_rs=FILES["host.rs"].replace("even", "odd"))
        self.assertIn(("toy:host/rounding", "unrecognized"), odd.uncovered()["unknowns"])
        self.assertEqual(slots(odd)["implementation"], "unknown")

    def test_code_that_differs_contradicts(self) -> None:
        view = graph(host_rs=FILES["host.rs"].replace("even", "up"))
        trace = view.trace(ROUNDING)
        self.assertEqual(trace.status, "contradicted")
        self.assertEqual(trace.conflicts, ("toy:host/rounding",))
        self.assertEqual(slots(view)["reference"], "linked")

    def test_changed_bound_contradicts(self) -> None:
        view = graph(circuit_rs=FILES["circuit.rs"].replace("-8, 8", "-8, 9"))
        self.assertEqual(slots(view, RANGE)["constraint"], "contradicted")
        self.assertEqual(view.trace(ROUNDING).status, "linked")

    def test_specification_that_contradicts_itself(self) -> None:
        payload = copy(graph().payload)
        second = copy(next(n for n in payload["nodes"] if n["id"] == ROUNDING))
        second["id"], second["value"]["mode"] = "toy:prose/rounding", "floor"
        payload["nodes"].append(second)
        trace = Graph(payload).trace(ROUNDING)
        self.assertEqual(trace.status, "contradicted")
        self.assertIn("specification_contradicts_itself", trace.reasons)

    def test_another_contract_does_not_contradict(self) -> None:
        payload = copy(graph().payload)
        payload["contracts"].append({**payload["contracts"][0], "id": "other"})
        second = copy(next(n for n in payload["nodes"] if n["id"] == ROUNDING))
        second.update(id="other:spec/rounding", contract="other", value={"type": "rounding", "mode": "floor"})
        payload["nodes"].append(second)
        view = Graph(payload)
        self.assertEqual(view.trace(ROUNDING).status, "linked")
        self.assertEqual(view.trace("other:spec/rounding").status, "unknown")

    def test_example_or_observation_is_not_a_rule(self) -> None:
        for standing in ("example", "observation"):
            payload = copy(graph().payload)
            payload["edges"] = []
            next(n for n in payload["nodes"] if n["id"] == ROUNDING)["standing"] = standing
            self.refused("not_traceable", Graph(payload).trace, ROUNDING)


class Refresh(ContractTest):
    def test_rounding_changed_everywhere_is_stale_not_linked(self) -> None:
        old = graph()
        new = graph(**{
            path.replace(".", "_"): FILES[path].replace("ties to even", "ties to up").replace("ties_to_even", "ties_to_up")
            for path in ("spec.json", "reference.py", "host.rs", "circuit.rs")
        })
        self.assertEqual(new.trace(ROUNDING).status, "linked")  # A fresh build sees equal text.
        view = carry(old, new)
        self.assertEqual(set(slots(view).values()), {"stale"})
        self.assertEqual(view.obligation("toy:obligation/total"), "stale")
        self.assertEqual(changes(old, new)["edited_in_place"], ["toy"])

    def test_edited_contract_voids_unrelated_mappings_too(self) -> None:
        old = graph()
        view = carry(old, graph(spec_json=FILES["spec.json"].replace("-8, 8", "-8, 7")))
        trace = view.trace(ROUNDING)
        self.assertEqual(trace.status, "stale")
        self.assertIn("contract_bytes_changed", trace.reasons)
        self.assertEqual(view.trace(RANGE).status, "contradicted")

    def test_changed_test_makes_only_its_slot_stale(self) -> None:
        view = carry(graph(), graph(test_rs=FILES["test.rs"].replace("-3", "-5")))
        self.assertEqual(slots(view), {"reference": "linked", "implementation": "linked", "constraint": "linked", "test": "stale"})
        self.assertEqual(view.obligation("toy:obligation/total"), "stale")

    def test_removed_implementation_is_stale(self) -> None:
        view = carry(graph(), graph(host_rs=""))
        self.assertEqual(slots(view)["implementation"], "stale")

    def test_moved_text_keeps_its_mapping(self) -> None:
        old, new = graph(), graph(host_rs="// one\n// two\n" + FILES["host.rs"])
        self.assertEqual(carry(old, new).trace(ROUNDING).status, "linked")
        self.assertEqual(changes(old, new)["changed"], [])

    def test_carry_twice_does_not_launder_a_change(self) -> None:
        old, new = graph(), graph(test_rs=FILES["test.rs"].replace("-3", "-5"))
        self.assertEqual(slots(carry(carry(old, new), new))["test"], "stale")

    def test_other_repository(self) -> None:
        other = build(MemorySource("example.invalid/synthetic/else", FILES), [CONTRACT], rules())
        self.refused("repository_mismatch", carry, graph(), other)


class Obligations(ContractTest):
    def test_an_unmapped_premise_stays_visible_when_a_test_exists(self) -> None:
        total, review = OBLIGATIONS
        missing = "toy:unknown/premise/scale"
        requested = [replace(total, depends=(*total.depends, "scale")),
                     replace(review, depends=(*review.depends, "scale"))]
        view = build(source(), [CONTRACT], rules(), requested)
        self.assertIn((missing, "not_modelled"), view.uncovered()["unknowns"])
        self.assertEqual(view.obligation(total.id), "stale")
        self.assertEqual(view.obligation(review.id), "open")
        self.assertEqual({e["from"] for e in view.payload["edges"] if e["to"] == missing}, {total.id, review.id})
        self.assertEqual(view.trace(ROUNDING).obligations, ((review.id, "open"), (total.id, "stale")))

    def test_states(self) -> None:
        view = graph()
        self.assertEqual(view.obligation("toy:obligation/total"), "sampled_test_present")
        self.assertEqual(view.obligation("toy:obligation/review"), "open")
        self.refused("not_an_obligation", view.obligation, ROUNDING)

    def test_missing_test_discharges_nothing(self) -> None:
        self.assertEqual(graph(test_rs="").obligation("toy:obligation/total"), "open")

    def test_contradicted_assumption_makes_an_obligation_stale(self) -> None:
        view = graph(circuit_rs=FILES["circuit.rs"].replace("-8, 8", "-8, 9"))
        self.assertEqual(view.obligation("toy:obligation/total"), "stale")
        self.assertEqual(view.obligation("toy:obligation/review"), "open")


class Refusals(ContractTest):
    def test_malformed_graphs(self) -> None:
        base = graph().payload
        pin = graph().digests[ROUNDING]

        def edit(change) -> dict:  # type: ignore[no-untyped-def]
            payload = copy(base)
            change(payload)
            return payload

        def node(payload: dict, key: str = ROUNDING) -> dict:
            return next(n for n in payload["nodes"] if n["id"] == key)

        def edge(payload: dict, relation: str) -> dict:
            return next(e for e in payload["edges"] if e["relation"] == relation)

        cases = [
            ("duplicate_node", lambda p: p["nodes"].append(node(p))),
            ("duplicate_contract", lambda p: p["contracts"].append(p["contracts"][0])),
            ("unknown_contract", lambda p: node(p).update(contract="none")),
            ("role_mismatch", lambda p: node(p).update(role="test")),
            ("role_mismatch", lambda p: node(p, "toy:host/rounding").update(role=None)),
            ("uncited_fact", lambda p: node(p).update(cite=None)),
            ("invalid_span", lambda p: node(p)["cite"].update(end=1)),
            ("invalid_span", lambda p: node(p)["cite"].update(path="elsewhere")),
            ("empty_interval", lambda p: node(p, RANGE)["value"].update(low=9)),
            ("edge_mismatch", lambda p: edge(p, "implements").update(relation="tests")),
            ("edge_mismatch", lambda p: edge(p, "implements").update(method="argument")),
            ("edge_mismatch", lambda p: edge(p, "discharges").update(method=None)),
            ("edge_mismatch", lambda p: edge(p, "discharges").update(to=ROUNDING, to_digest=pin)),
            ("edge_mismatch", lambda p: edge(p, "depends_on").update({"from": ROUNDING, "from_digest": pin})),
            ("schema_violation", lambda p: node(p)["value"].update(mode="approximately")),
        ]
        for code, change in cases:
            with self.subTest(code=code):
                self.refused(code, Graph, edit(change))

    def test_an_edge_cannot_equate_different_values(self) -> None:
        view = graph(host_rs=FILES["host.rs"].replace("even", "up"))
        payload = copy(view.payload)
        payload["edges"].append({
            "relation": "implements", "method": None,
            "from": "toy:host/rounding", "from_digest": view.digests["toy:host/rounding"],
            "to": ROUNDING, "to_digest": view.digests[ROUNDING],
        })
        self.refused("edge_mismatch", Graph, payload)

    def test_missing_contract_and_unknown_node(self) -> None:
        self.refused("contract_not_found", graph, spec_json="")
        self.refused("unknown_node", graph().trace, "toy:spec/none")


class Records(ContractTest):
    def test_a_link_is_never_a_verdict(self) -> None:
        view = graph()
        record = seal(
            kind="spec_graph.graph", subject_id="synthetic:spec:1", payload=view.payload,
            purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
        )
        trace = seal_trace(record, ROUNDING, actor=ACTOR, created_at=NOW)
        self.assertEqual(trace["payload"]["status"], "linked")
        self.assertEqual(trace["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(trace["envelope"]["inputs"][0]["digest"], record["envelope"]["digest"])
        self.refused("wrong_kind", seal_trace, trace, ROUNDING, actor=ACTOR, created_at=NOW)
        altered = copy(record)
        altered["payload"]["nodes"].pop()
        self.refused("digest_mismatch", seal_trace, altered, ROUNDING, actor=ACTOR, created_at=NOW)


class Impact(ContractTest):
    def report(self, *, base: dict | None = None, **changed: str) -> dict:
        return impact(graph(**(base or {})), graph(**changed))

    def rule(self, report: dict, key: str = ROUNDING) -> dict:
        return next(row for row in report["rules"] if row["rule"] == key)

    def test_no_change(self) -> None:
        report = self.report()
        self.assertEqual(report["rules"], [])
        self.assertEqual({row["state"] for row in report["contracts"]}, {"unchanged"})

    def test_rule_edited_in_place(self) -> None:
        report = self.report(spec_json=FILES["spec.json"].replace("to even", "to up"))
        self.assertEqual(report["contracts"][0]["state"], "edited_in_place")
        row = self.rule(report)
        self.assertEqual(row["causes"], ["contract_edited_in_place", "rule_changed"])
        self.assertEqual((row["before"]["mode"], row["after"]["mode"]), ("nearest_ties_even", "nearest_ties_up"))
        self.assertEqual(row["status"], "contradicted")
        self.assertEqual({p["path"] for p in row["places"]}, {"reference.py", "host.rs", "circuit.rs", "test.rs"})
        self.assertEqual({o["id"]: o["state"] for o in row["obligations"]},
                         {"toy:obligation/total": "stale", "toy:obligation/review": "stale"})
        # The other rule kept its text, but its contract is no longer the one that was mapped.
        self.assertEqual(self.rule(report, RANGE)["causes"], ["contract_edited_in_place"])

    def test_rule_and_code_changed_together_is_not_linked(self) -> None:
        changed = {name.replace(".", "_"): FILES[name].replace("ties to even", "ties to up").replace("to_even", "to_up")
                   for name in ("spec.json", "reference.py", "host.rs", "circuit.rs")}
        changed["spec_json"] = changed["spec_json"].replace("toy-1.0.0", "toy-2.0.0")
        report = self.report(**changed)
        self.assertEqual((report["contracts"][0]["before"], report["contracts"][0]["after"],
                          report["contracts"][0]["state"]), ("toy-1.0.0", "toy-2.0.0", "new_version"))
        self.assertEqual(self.rule(report)["status"], "stale")

    def test_only_code_changed(self) -> None:
        report = self.report(host_rs=FILES["host.rs"].replace("even", "up"))
        self.assertEqual([row["rule"] for row in report["rules"]], [ROUNDING])
        row = self.rule(report)
        self.assertEqual((row["causes"], row["status"]), (["implementation_changed"], "contradicted"))
        changed = [p for p in row["places"] if p["change"] == "changed"]
        self.assertEqual([(p["node"], p["path"], p["line"]) for p in changed], [("toy:host/rounding", "host.rs", 1)])

    def test_changed_and_removed_test(self) -> None:
        report = self.report(test_rs=FILES["test.rs"].replace("-2", "-1"))
        self.assertEqual({row["rule"]: row["causes"] for row in report["rules"]},
                         {ROUNDING: ["test_changed"], RANGE: ["test_changed"]})
        gone = self.rule(self.report(test_rs=""))
        self.assertEqual((gone["status"], gone["causes"]), ("stale", ["test_lost"]))
        self.assertEqual(self.rule(self.report(base={"test_rs": ""}))["causes"], ["test_found"])

    def test_removed_and_added_rule(self) -> None:
        without = FILES["spec.json"].replace('  "rounding": "ties to even",\n', "")
        row = self.rule(self.report(spec_json=without))
        self.assertEqual((row["status"], row["after"]["type"]), ("gone", "unknown"))
        self.assertIn("rule_lost", row["causes"])
        back = self.rule(self.report(base={"spec_json": without}))
        self.assertEqual(back["before"]["type"], "unknown")

    def test_code_that_moved_is_not_affected(self) -> None:
        self.assertEqual(self.report(host_rs="\n\n" + FILES["host.rs"])["rules"], [])

    def test_contract_naming_another_version(self) -> None:
        def two(text: str) -> Graph:
            other = Contract("next", "next.json", r'"version": "([^"]+)"')
            names = Rule("next", "base", "spec", "next.json", r'"base": "([^"]+)"',
                         lambda m: {"type": "parameter", "value": m[1]})
            files = {**FILES, "spec.json": text, "next.json": '{"version": "n-1", "base": "toy-1.0.0"}'}
            return build(MemorySource(REPO, files), [CONTRACT, other], [*rules(), names], OBLIGATIONS)

        report = impact(two(FILES["spec.json"]), two(FILES["spec.json"].replace("toy-1.0.0", "toy-2.0.0")))
        row = next(row for row in report["contracts"] if row["contract"] == "toy")
        self.assertEqual((row["state"], row["named_by"]), ("new_version", ["next:spec/base"]))

    def test_obligations_change_without_any_rule(self) -> None:
        """Weakening what has to be proved is a change, even when every text and rule is the same."""
        first = OBLIGATIONS[0]
        self.assertGreater(len(first.depends), 1)
        self.assertTrue(first.discharged)

        def report(*after: Obligation) -> dict[str, dict]:
            old = build(source(), [CONTRACT], rules(), OBLIGATIONS)
            found = impact(old, build(source(), [CONTRACT], rules(), after))
            self.assertEqual(found["rules"], [])
            return {row["id"]: row for row in found["obligations"]}

        rest, met = OBLIGATIONS[1:], graph().obligation(first.id)
        self.assertEqual(report(*OBLIGATIONS), {})
        gone = report(*rest)[first.id]
        self.assertEqual((gone["causes"], gone["state"], gone["after"]), (["obligation_removed"], "gone", None))
        weak = report(replace(first, statement="Some inputs work."), *rest)[first.id]
        self.assertEqual((weak["causes"], weak["state"]), (["obligation_reworded"], "stale"))
        self.assertEqual((weak["before"], weak["after"]), (first.statement, "Some inputs work."))
        less = report(replace(first, depends=first.depends[:1]), *rest)[first.id]
        self.assertEqual((less["causes"], less["state"]), (["dependency_dropped"], met))
        unmet = report(replace(first, discharged=()), *rest)[first.id]
        self.assertEqual((unmet["causes"], unmet["state"]), (["discharge_dropped"], "open"))
        extra = Obligation("toy", "extra", "Another one.", first.depends[:1])
        new = report(*OBLIGATIONS, extra)
        self.assertEqual({key: (row["causes"], row["state"]) for key, row in new.items()},
                         {extra.id: (["obligation_added"], "open")})

    def test_obligation_that_lost_its_test(self) -> None:
        rows = {row["id"]: row["causes"] for row in self.report(test_rs="")["obligations"]}
        self.assertEqual(rows, {OBLIGATIONS[0].id: ["discharge_dropped"]})

    def test_joined_to_the_code_index(self) -> None:
        view, index = graph(), build_index(source())
        rows = {row["node"]: row for row in symbols_at(view, index, list(view.nodes))}
        self.assertEqual(rows["toy:ref/rounding"]["symbol"], f"{REPO}#item:reference.halve")
        self.assertNotIn("toy:obligation/total", rows)
        other = build_index(source(host_rs=""))
        self.refused("commit_mismatch", symbols_at, view, other, ["toy:ref/rounding"])


class CoreRules(ContractTest):
    def test_a_repository_without_the_code_is_all_unknown(self) -> None:
        heads = {
            core.JSON: '"contract_version": "x-1"', core.PRIVATE_JSON: '"contract_version": "x-1"',
            "specs/privacy/sensitivity-pilot-a1-v1.json": '"version": "x-1"', core.AGGREGATION: '"version": "x-1"',
            "specs/m0/relation-v0.1.md": "# Standalone local transition relation, version 0.1\n",
        }
        view = core.load(MemorySource(REPO, heads))
        self.assertEqual(view.traces(), [])
        self.assertEqual(
            sum(reason == "not_found" for _, reason in view.uncovered()["unknowns"]), len(core.RULES)
        )
        self.assertEqual({state for _, state in view.uncovered()["obligations"]}, {"open"})


class ObligationBindings(ContractTest):
    def row(self, newer: Graph, obligation: Obligation = OBLIGATIONS[0]) -> dict:
        return next(row for row in impact(graph(), newer)["obligations"] if row["id"] == obligation.id)

    def test_discharge_change_and_movement(self) -> None:
        for old, new in (("-2", "-1"), ("-3", "-5"), ("assert_eq!", "assert_ne!")):
            with self.subTest(new=new):
                edited = graph(test_rs=FILES["test.rs"].replace(old, new))
                row = self.row(edited)
                self.assertEqual((row["causes"], row["state"]), (["discharge_changed"], "stale"))
        self.assertEqual(impact(graph(), graph(test_rs="\n\n" + FILES["test.rs"]))["obligations"], [])

    def test_changing_only_the_discharge_method_requires_reconsideration(self) -> None:
        original = OBLIGATIONS[0]
        for method in ("exhaustive_test", "argument"):
            with self.subTest(method=method):
                changed = replace(original, discharged=(("toy:test/boundary", method),))
                current = build(source(), [CONTRACT], rules(), [changed, OBLIGATIONS[1]])
                report = impact(graph(), current)
                self.assertEqual(report["rules"], [])
                self.assertEqual([(row["causes"], row["state"]) for row in report["obligations"]],
                                 [(["discharge_method_changed"], "stale")])

    def test_unavailable_normative_input_cannot_leave_the_obligation_discharged(self) -> None:
        for old, new in (("ties to even", "ties to unknown"), ('  "rounding": "ties to even",\n', ""),
                         ("ties to even", "ties to even then up")):
            with self.subTest(spec=new):
                # The last form still contains the original regex match, but
                # changes the normative contract bytes, so carried evidence is stale.
                updated = graph(spec_json=FILES["spec.json"].replace(old, new))
                found = self.row(updated)
                self.assertEqual(found["state"], "stale")
        missing = graph(spec_json=FILES["spec.json"].replace("ties to even", "ties to unknown"))
        self.assertEqual(missing.obligation(OBLIGATIONS[0].id), "stale")

    def test_unit_or_bound_change_invalidates_an_unchanged_obligation_statement(self) -> None:
        for new_value in ({"unit": "milliseconds"}, {"low": -9}, {"stage": "output"}):
            with self.subTest(value=new_value):
                stated = [replace(rule, value=lambda match, read=rule.value: read(match) | new_value)
                          if rule.id == RANGE else rule for rule in rules()]
                row = self.row(build(source(), [CONTRACT], stated, OBLIGATIONS))
                self.assertIn("dependency_changed", row["causes"])
                self.assertEqual((row["before"], row["after"], row["state"]),
                                 (OBLIGATIONS[0].statement, OBLIGATIONS[0].statement, "stale"))

    def test_repurposing_an_identifier_does_not_keep_its_old_obligation(self) -> None:
        rule = Rule("toy", "total", "obligation", "spec.json", r'"range": \[(-?\d+),',
                    lambda found: {"type": "parameter", "value": int(found[1])})
        replaced = build(source(), [CONTRACT], [*rules(), rule], OBLIGATIONS[1:])
        self.assertEqual(self.row(replaced)["state"], "gone")
        rows = impact(replaced, graph())["obligations"]
        self.assertEqual(rows[0]["causes"], ["obligation_added"])
