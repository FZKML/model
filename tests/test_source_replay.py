"""Synthetic source bytes through retrieval, inference, and rendering (#242)."""

from pathlib import Path
import random
import sys
from threading import Event
import unittest

from fzkml_common import ContractError, canonical
from gateway.__main__ import lines
from gateway.desk import Desk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
from protocol.source_replay.replay import ARMS, Oracle, Transport, _query, manifest, run, suite
from protocol.source_replay.scenarios import CORE, LIB, make


class SourceReplayTest(unittest.TestCase):
    def test_manifest_has_ten_distinct_pairs_per_family(self) -> None:
        cases = suite()
        self.assertEqual(len(cases), 60)
        self.assertEqual(len({case.id for case in cases}), 60)
        for case in cases:
            with self.subTest(case.id):
                repo = case.world["repositories"][case.family == "core_os_imports"]
                self.assertEqual(len(repo["revisions"][-1]["files"]), 1)

    def test_smoke_is_stable_when_shuffled_and_repeatable(self) -> None:
        cases = suite(smoke=True)
        first = run(cases)
        random.Random(8125).shuffle(cases)
        other = run(cases)
        self.assertEqual(first["stable_digest"], other["stable_digest"])
        stable = first["stable"]
        self.assertEqual((stable["pairs"], stable["questions"], len(stable["rows"])), (6, 12, 12 * len(ARMS)))
        self.assertEqual(stable["support"], "unassessed")
        self.assertEqual(stable["independent_inference_samples"], 0)
        self.assertTrue(all(not row["unauthorized"] for row in stable["rows"]))
        self.assertTrue(all(row["first_failure"] is None for row in stable["rows"] if row["arm"] == "retrieval"))
        stale = {(row["family"], row["side"]): row for row in stable["rows"] if row["arm"] == "stale"}
        self.assertTrue(all(stale[family, "before"]["mode"] == "answered" for family in stable["families"]))
        for family in ("changed_tests", "citations", "rust_features"):
            self.assertEqual(stale[family, "after"]["first_failure"], "citation")
        wrong = [row for row in stable["rows"] if row["arm"] == "incorrect" and row["side"] == "before"]
        self.assertEqual({row["first_failure"] for row in wrong}, {"citation"})
        abstained = [row for row in stable["rows"] if row["arm"] == "abstaining" and row["side"] == "before"]
        self.assertTrue(all(row["intentional_abstention"] and row["first_failure"] == "generation" for row in abstained))
        self.assertEqual(first["stable"]["families"]["citations"]["retrieval"]["paired_change_sensitivity"],
                         {"detected": 1, "pairs": 1})
        self.assertNotIn(b"PRIVATE_REPLAY_CANARY", canonical(stable))

    def test_duplicate_cases_cannot_change_the_denominator(self) -> None:
        case = make("citations", 0)
        with self.assertRaises(ContractError) as found:
            run([case, case])
        self.assertEqual(found.exception.code, "invalid_replay_cases")


class SourceFaultTest(unittest.TestCase):
    def desk(self, family: str):
        case = make(family, 0)
        host = Desk(case.world)
        self.addCleanup(host.store.close)
        self.addCleanup(host.ledger.close)
        transport = Transport(host.identity)
        host.gateway.provider = transport
        return case, host, transport

    def test_broken_pin_is_visible_without_an_import_citation(self) -> None:
        case, host, _ = self.desk("core_os_imports")
        query = _query(host, case, case.after)
        result = host.engine.ask(host.access(), query, host.now)["payload"]
        self.assertEqual({row["status"] for row in result["items"]}, {"pinned_elsewhere"})
        self.assertTrue(all(row["citation"]["repository"] != CORE for row in result["items"]))
        self.assertIn("cross_repository_version_mismatch", {row["code"] for row in result["findings"]})

    def test_missing_base_stops_before_provider_call(self) -> None:
        case, host, transport = self.desk("changed_tests")
        query = _query(host, case, case.after)
        query["repositories"][0]["base"] = None
        result = host.answerer.answer(host.session(), host.question(query))
        self.assertEqual((result.mode, result.reason, transport.calls), ("abstained", "no_base_revision", []))

    def test_revocation_during_inference_prevents_rendering(self) -> None:
        case, host, transport = self.desk("citations")
        ready = Event()
        transport.after_complete = ready.set
        changed = False

        def clock() -> str:
            nonlocal changed
            if ready.is_set() and not changed:
                host.withdraw_right(CORE, LIB)
                changed = True
            return host.now

        host.gateway.clock = clock
        result = host.answerer.answer(host.session(), host.question(_query(host, case, case.before)))
        self.assertEqual((result.mode, len(transport.calls), result.statements, result.passages), ("abstained", 1, (), ()))
        self.assertTrue(changed)
        self.assertEqual(result.reason, "stale_answer")
        self.assertNotIn("sample_00", "\n".join(lines(result)))

    def test_true_quote_with_wrong_subject_is_explicitly_unassessed(self) -> None:
        case, host, transport = self.desk("citations")
        transport.arm = "wrong_subject"
        result = host.answerer.answer(host.session(), host.question(_query(host, case, case.before), **manifest()["limits"]))
        self.assertEqual(result.mode, "answered")
        self.assertEqual(result.record["payload"]["statements"][0]["support"], "not_checked")
        self.assertIn("was not checked", "\n".join(lines(result)))
        quote, = result.statements[0].quotes
        self.assertTrue(Oracle(case).text(quote.passage.citation, quote.lines))
