"""Request-local facts reuse exact bytes, within a bounded footprint."""

import random
import unittest
from unittest.mock import patch

from engineering_query.demo import CORE, SUM, request
from fzkml_common import ContractError, sha256
from gateway.__main__ import fresh
from gateway.context_facts import MAX_BLOBS, MAX_BYTES, MAX_SPANS, ContextFacts, verified_text
from gateway.packing import LIMIT, EvidencePlan, select
from gateway.statements import Passage
from repo_index.source import object_id
from repo_index.text import split_lines
from trust_boundary.labels import Label


def cited(body: bytes, index: int, text: str, commit: str = "a" * 40) -> dict:
    return {"repository": "synthetic", "commit": commit, "tree": commit, "blob": object_id("blob", body),
            "span": [index, index], "lines": sha256(text.encode())}


class ContextFactsTest(unittest.TestCase):
    def test_packing_serializes_only_the_first_fitting_set(self) -> None:
        citation = {**cited(b"line", 1, "line"), "path": "src/lib.rs", "symbol": "line"}
        passages = tuple(Passage(f"p{n}", citation, "synthetic", ("caller",), "cited line") for n in range(400))
        evidence = EvidencePlan(passages, frozenset({"p399"}), {}, frozenset(), False)
        shown = Passage.shown
        serialized = []

        def capture(passage):
            serialized.append(passage.id)
            return shown(passage)

        with patch.object(Passage, "shown", capture):
            _, selected, tokens = select(evidence, (), len, LIMIT, Label("internal", trusted=False))
        self.assertEqual(serialized, [passage.id for passage in selected])
        self.assertEqual((len(serialized), tokens, serialized[-1]), (LIMIT, LIMIT, "p399"))

    def test_render_reopens_the_blob_even_with_a_verified_citation(self) -> None:
        body = b"alpha\nbeta"
        citation = cited(body, 2, "beta")
        cache = ContextFacts(("synthetic reader",))
        self.assertEqual(cache.resolve(lambda _: body)(citation), "beta")
        opened = []

        def reopen(_):
            opened.append(True)
            return body

        final = cache.resolve(reopen)
        self.assertEqual(final(citation), "beta")
        self.assertEqual(final(citation), "beta")
        self.assertEqual(opened, [True])
        self.assertEqual((cache.hits, cache.misses), (2, 1))
        with self.assertRaisesRegex(ContractError, "citation_mismatch"):
            cache.resolve(lambda _: b"alpha\nchanged")(citation)
        with self.assertRaisesRegex(ContractError, "citation_mismatch"):
            cache.resolve(reopen)(citation | {"lines": sha256(b"gamma")})

    def test_bounded_full_span_parity(self) -> None:
        rng = random.Random(234)
        cache = ContextFacts(("synthetic reader",))
        texts = [f"line[{n}]\t{rng.randrange(10**12)}" for n in range(600)]
        body = "\n".join(texts).encode()
        resolve = cache.resolve(lambda _: body)
        for n in rng.sample(range(1, len(texts) + 1), len(texts)):
            citation = cited(body, n, texts[n - 1], str(n % 12) * 40)
            self.assertEqual(resolve(citation), verified_text(texts, citation))
        self.assertLessEqual(len(cache.blobs), MAX_BLOBS)
        self.assertLessEqual(cache.spans, MAX_SPANS)
        self.assertLessEqual(cache.size, MAX_BYTES)
        large = b"x" * (MAX_BYTES + 1)
        citation = cited(large, 1, large.decode(), "f" * 40)
        self.assertEqual(cache.resolve(lambda _: large)(citation), verified_text(split_lines(large.decode()), citation))
        self.assertLessEqual(cache.size, MAX_BYTES)

    def test_revision_change_during_final_blob_read_abstains(self) -> None:
        desk = fresh()
        self.addCleanup(desk.store.close)
        self.addCleanup(desk.ledger.close)
        asked = desk.question(request(desk, "definition", SUM, "r2", "r1"), fallback="retrieval_only")
        blob = desk.answerer._blob
        rendering = False

        def watch(stage: str) -> None:
            nonlocal rendering
            rendering = stage == "render"

        def move_ref(citation):
            body = blob(citation)
            if rendering:
                desk.workspace.refs.observe(CORE, "main", desk.commits[CORE, "r1"], set())
            return body

        desk.answerer.watch = watch
        with patch.object(desk.answerer, "_blob", move_ref):
            answer = desk.answerer.answer(desk.session(), asked)
        self.assertEqual((answer.mode, answer.reason), ("abstained", "stale_answer"))
        self.assertFalse(answer.passages or answer.statements or answer.record["payload"]["passages"])
