"""Legacy quotes remain visible evidence without asserting the proposed inference (#233)."""

import unittest

from engineering_query.demo import CORE, SUM
from fzkml_common import sha256
from gateway.__main__ import lines
from gateway.statements import Passage, read_statements
from test_gateway_answers import THERE, AnswerCase, said


class LegacyStatements(unittest.TestCase):
    def test_exact_quote_does_not_render_the_proposed_inference(self) -> None:
        excerpt = "The emulator measured 12 milliseconds for the supported inputs under the stated assumptions."
        citation = {"repository": CORE, "commit": "a" * 40, "path": "spec.md", "symbol": "latency",
                    "span": [7, 7], "lines": sha256(excerpt.encode())}
        passage = Passage("p1", citation, "source:git_blob:" + "1" * 64, ("definition",), excerpt)
        for prose in (
            "The physical host was measured.",
            "The platform met its production deadline.",
            "The operation always uses 12 milliseconds.",
            "The operation never uses 12 milliseconds.",
            "The operation took 12 seconds.",
            "The upper bound is 12 milliseconds.",
            "The lower bound is 12 milliseconds.",
            "The emulator did not measure the operation.",
            "The independent reviewer endorsed the result.",
            "The result is unconditional.",
            "The same result holds on the next revision.",
            "The result makes the worker safe.",
        ):
            with self.subTest(prose=prose):
                [statement] = read_statements(said((prose, "p1", excerpt)), [passage])
                self.assertEqual(statement.text, "Source excerpts")
                [quote] = statement.quotes
                self.assertEqual((quote.text, quote.lines), (excerpt, (7, 7)))
                self.assertEqual(quote.digest()["source"], passage.source)


class RenderedLegacy(AnswerCase):
    def test_the_public_answer_and_receipt_use_the_checked_excerpts(self) -> None:
        self.desk()
        inference = "This function always succeeds with every input."
        answer = self.ask("definition", SUM, "r1", None, said((inference, "p1", THERE)), fallback="none")
        self.assertEqual(answer.mode, "answered")
        rendered = "\n".join(lines(answer))
        self.assertIn(THERE, rendered)
        self.assertNotIn(inference, rendered)
        [recorded] = answer.record["payload"]["statements"]
        self.assertEqual(recorded["support"], "not_checked")
        self.assertEqual(recorded["text"], sha256(b"Source excerpts"))

    def test_withdrawal_before_render_hides_both_inference_and_quote(self) -> None:
        desk = self.desk()
        desk.answerer.watch = lambda stage: desk.withdraw_right(CORE, "src/lib.rs") if stage == "render" else None
        answer = self.ask("definition", SUM, "r1", None, said(("Always succeeds.", "p1", THERE)), fallback="none")
        self.abstained("stale_answer", answer, (2, 1))
        self.assertNotIn(THERE, "\n".join(lines(answer)))
