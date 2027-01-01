"""Boundaries from the real query generator and the exact-template selector."""

import json
import random
import unittest
from typing import Any
from unittest.mock import patch

from engineering_query.bench import world
from engineering_query.demo import CORE
from fzkml_common import ContractError, canonical
from gateway.desk import Desk
from gateway.messages import Message
from gateway.packing import LIMIT, plan, select
from trust_boundary.labels import Label

BASE, HEAD = "1" * 40, "2" * 40
QUERY = {"repositories": [{"id": CORE, "base": BASE, "commit": HEAD}]}
LABEL = Label("internal", trusted=False)


def item(number: int, role: str, *, name: str = "", about: str | None = None, status: str = "changed",
         notes: tuple[str, ...] = ()) -> dict[str, Any]:
    commit = BASE if role == "before" else HEAD
    name = name or f"symbol_{number:03d}"
    return {"role": role, "status": status, "subject": name, "about": about, "notes": notes,
            "source": f"source:git_blob:{number:064x}", "citation": {
                "repository": CORE, "commit": commit, "tree": commit, "path": f"src/{number}.rs",
                "blob": f"{number:040x}", "lines": f"sha256:{number:064x}", "span": [8, 8], "symbol": name,
            }}


def planned(items: list[dict[str, Any]], *findings: str) -> Any:
    return plan({"items": items, "findings": [{"code": name} for name in findings]}, QUERY,
                lambda cited: f"the whole {cited['path']} at the pin")


class SelectionTest(unittest.TestCase):
    def test_exact_budget_and_late_side(self) -> None:
        for size in (63, 64, 65, 66, 400):
            with self.subTest(size=size):
                before = item(0, "before", name="old", about="new", status="renamed", notes=("file_moved",))
                after = item(size - 1, "after", name="new", about="old", status="renamed")
                # Sources sort before the latter change in input. They cannot consume the two reserved places.
                rows = [before, *(item(i, "candidate") for i in range(1, size - 1)), after]
                for ordered in (rows, random.Random(238).sample(rows, len(rows))):
                    evidence = planned(ordered)
                    head = (Message("system", "use pinned citations", LABEL),)
                    calls = []

                    def count(messages: Any) -> int:
                        calls.append(len(messages))
                        return len(messages)

                    messages, selected, total = select(evidence, head, count, 3, LABEL)
                    self.assertEqual((total, tuple(p.roles for p in selected)), (3, (("before",), ("after",))))
                    self.assertEqual(json.loads(messages[1].text)["qualifiers"], ["file_moved"])
                    self.assertEqual((selected[0].citation["commit"], selected[1].citation["commit"]), (BASE, HEAD))
                    with self.assertRaisesRegex(ContractError, "evidence_too_large"):
                        select(evidence, head, count, 2, LABEL)
                    _, full, total = select(evidence, head, count, size + 1, LABEL)
                    self.assertEqual((len(full), total), (min(size, LIMIT), min(size, LIMIT) + 1))
                    self.assertEqual(full, select(planned(rows), head, len, size + 1, LABEL)[1])
                    self.assertEqual(canonical(selected[1].citation), canonical(after["citation"]))

    def test_missing_group_and_upstream_omissions_do_not_invoke_the_counter(self) -> None:
        before = item(1, "before", about="symbol_002")
        other = item(2, "after", about="someone_else")
        valid = item(2, "after", about="symbol_001")
        for evidence in (planned([before, other]), planned([before, valid], "items_left_out"),
                         planned([before, valid], "findings_left_out")):
            with self.assertRaisesRegex(ContractError, "evidence_incomplete"):
                select(evidence, (), lambda _: self.fail("counted incomplete context"), 1000, LABEL)

    def test_coincident_roles_and_required_qualifiers(self) -> None:
        claim = item(1, "claim", name="the_claim", notes=("parameter_not_covered",))
        rule = {**claim, "role": "rule", "notes": ("revision_mismatch",)}
        assumption = item(2, "dependency", about="the_claim", status="assumed")
        counter = item(3, "counter_evidence", about="the_claim", status="contradicts")
        evidence = planned([counter, assumption, rule, claim])
        messages, selected, _ = select(evidence, (), len, 3, LABEL)
        self.assertEqual([p.roles for p in selected], [("claim", "rule"), ("counter_evidence",), ("dependency",)])
        self.assertEqual(json.loads(messages[0].text)["qualifiers"], ["parameter_not_covered", "revision_mismatch"])
        with self.assertRaisesRegex(ContractError, "evidence_too_large"):
            select(evidence, (), len, 2, LABEL)

    def test_one_sided_change_requires_the_other_pinned_revision(self) -> None:
        added = item(1, "after", status="added")
        removed = item(2, "before", status="deleted")
        self.assertEqual(planned([added, removed]).absence, {(CORE, BASE), (CORE, HEAD)})


class GeneratedTest(unittest.TestCase):
    def _desk(self, pairs: int, extra: int = 0, hidden: bool = False) -> Desk:
        data = world(2)
        old, new = data["repositories"][0]["revisions"]
        for index, revision in enumerate((old, new)):
            lines = [line for n in range(pairs + index * extra) for line in
                     (f"pub fn f{n}() -> u64 {{", f"    {n + index}", "}")]
            revision["files"] = [{"path": "src/lib.rs", "lines": lines}]
        if hidden:
            old["files"].append({"path": "src/hidden.rs", "lines": ["pub fn signal() {}"]})
            data["grants"][0]["paths"] = ["src/lib.rs"]
        data["grants"][0]["operations"] = ["retrieval", "rag"]
        desk = Desk(data)
        self.addCleanup(desk.store.close)
        self.addCleanup(desk.ledger.close)
        return desk

    def _question(self, desk: Desk) -> dict[str, Any]:
        return {"schema_version": "1.0.0", "question": "changes", "symbol": None,
                "caller": "worker:reader", "purpose": "engineering", "audience": "organization",
                "destination": "local_model", "repositories": [{"id": CORE, "commit": desk.commits[CORE, "r2"],
                                                                 "base": desk.commits[CORE, "r1"]}]}

    def test_real_generator_fills_sixty_four_and_refuses_sixty_five_or_more(self) -> None:
        for pairs, extra, size in ((31, 1, 63), (32, 0, 64), (32, 1, 65), (33, 0, 66), (200, 0, 400)):
            with self.subTest(size=size):
                desk = self._desk(pairs, extra)
                query = self._question(desk)
                session = desk.session()
                actual = desk.engine.ask(session.access, query, desk.now)["payload"]["items"]
                self.assertEqual(len(actual), size)
                # A large template budget isolates the passage limit. The mock provider remains disabled.
                calls = []

                def stop(_session: Any, messages: Any, _wanted: Any, _work: Any) -> Any:
                    calls.append(messages)
                    raise ContractError("synthetic_stop")

                with patch.object(desk.answerer, "_infer", side_effect=stop):
                    answer = desk.answerer.answer(session, desk.question(query, max_input_tokens=4096, fallback="none"))
                self.assertEqual(len(calls), int(size <= LIMIT))
                self.assertEqual(answer.reason, "synthetic_stop" if calls else "evidence_too_large")
                self.assertEqual(desk.provider.seen, [])
                if calls:
                    prompt = [json.loads(msg.text) for msg in calls[0] if msg.source]
                    self.assertEqual(len(prompt), size)
                    self.assertEqual(sum("before" in p["roles"] for p in prompt), pairs)
                    self.assertEqual(sum("after" in p["roles"] for p in prompt), pairs + extra)
                else:
                    self.assertEqual(answer.record["payload"]["passages"], [])
                    self.assertEqual(answer.record["payload"]["passages_left_out"], size)
                    if size == 66:
                        fallback = desk.answerer.answer(session, desk.question(query, fallback="retrieval_only"))
                        self.assertEqual((fallback.mode, len(fallback.passages)), ("retrieval_only", LIMIT))
                        self.assertEqual(fallback.record["payload"]["passages_left_out"], 2)
                        self.assertIn("complete_mandatory_evidence", fallback.do_not_assume)

    def test_upstream_cap_does_not_turn_partial_results_into_an_addition(self) -> None:
        desk = self._desk(201)
        query = self._question(desk)
        session = desk.session()
        evidence = desk.engine.ask(session.access, query, desk.now)["payload"]
        self.assertEqual(len(evidence["items"]), 400)
        self.assertIn({"code": "items_left_out", "subject": None, "count": 2}, evidence["findings"])
        answer = desk.answerer.answer(session, desk.question(query, fallback="none"))
        self.assertEqual((answer.mode, answer.reason), ("abstained", "evidence_incomplete"))
        self.assertEqual(desk.provider.seen, [])

    def test_grant_gaps_do_not_look_like_a_genuine_addition(self) -> None:
        desk = self._desk(2, extra=1, hidden=True)
        query = self._question(desk)
        answer = desk.answerer.answer(desk.session(), desk.question(query, fallback="none"))
        self.assertEqual((answer.mode, answer.reason), ("abstained", "evidence_incomplete"))
        fallback = desk.answerer.answer(desk.session(), desk.question(query, fallback="retrieval_only"))
        self.assertEqual((fallback.mode, fallback.reason), ("retrieval_only", "evidence_incomplete"))
        self.assertIn("complete_mandatory_evidence", fallback.do_not_assume)
        self.assertFalse(any({"added", "deleted"}.intersection(passage.states) for passage in fallback.passages))
        self.assertEqual(desk.provider.seen, [])
