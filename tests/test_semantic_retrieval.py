"""Search by meaning (#167): what may be embedded, what happens when a model fails, and how rankings join."""

import json
import unittest
from dataclasses import replace

from semantic_support import (
    CORE,
    LOW,
    NOW,
    OS,
    SECRET,
    Judge,
    Rights,
    Spy,
    World,
    about,
    identity,
    places,
)
from support import ContractTest

from fzkml_common import ContractError, canonical
from repo_index import MemorySource
from repo_index import build as build_index
from retrieval import check_answer
from retrieval.benchmark import ACTOR
from semantic_retrieval import Answer, Graph, Model, Settings, Unavailable
from semantic_retrieval.fusion import SCALE, choose, expand, reciprocal, repeats, tokens_at_most
from semantic_retrieval.provider import admit
from semantic_retrieval.quality import (
    PRACTICE,
    WAYS,
    Desk,
    Item,
    calibrate,
    gain,
    grades,
    practice,
    summary,
    sweep,
)
from semantic_retrieval.synthetic import OverlapReranker, WordEmbedder
from semantic_retrieval.vectors import ONE, Partition, Vector, checked, similarity

REWORDED = "Which ceiling applies to a vombat?"


class ModelTest(ContractTest):
    def test_only_local_stand_ins_run(self) -> None:
        model = WordEmbedder().model
        self.assertIs(admit(model, "embedding"), model)
        for code, change in (
            ("wrong_model_role", {"role": "reranking"}), ("hosted_model_refused", {"placement": "hosted"}),
            ("model_not_authorized", {"synthetic": False}), ("model_not_authorized", {"synthetic": 1}),
        ):
            self.refused(code, admit, replace(model, **change), "embedding")
        for change in (
            {"build": "main"}, {"tokenizer": ""}, {"pooling": "best"}, {"normalization": "some"}, {"quantization": "float32"},
            {"dimensions": 0}, {"dimensions": 9000}, {"dimensions": True}, {"name": ""}, {"query_prefix": "x" * 1001},
        ):
            self.refused("incomplete_model_identity", admit, replace(model, **change), "embedding")
        self.refused("incomplete_model_identity", admit, replace(OverlapReranker().model, dimensions=4), "reranking")

    def test_every_part_of_the_identity_counts(self) -> None:
        model = WordEmbedder().model
        digest = "sha256:" + "1" * 64
        changes = {
            "name": "other", "role": "reranking", "build": digest, "tokenizer": digest, "dimensions": 8, "pooling": "cls",
            "query_prefix": "q", "passage_prefix": "p", "normalization": "none", "quantization": "int4", "placement": "hosted",
            "synthetic": False,
        }
        self.assertEqual(set(changes), set(model.described()))
        self.assertEqual(len({model.digest, *(replace(model, **{key: value}).digest for key, value in changes.items())}), 13)

    def test_service_needs_admitted_models(self) -> None:
        self.refused("hosted_model_refused", World, Spy(placement="hosted"))
        self.refused("model_not_authorized", World, Spy(synthetic=False))
        self.refused("wrong_model_role", World, None, Spy())
        for wrong in ({"mode": "magic"}, {"depth": 0}, {"rerank_depth": 60}, {"least_similarity": 0},
                      {"least_similarity": ONE + 1}, {"tokens": 0}, {"neighbours": -1}, {"least_confidence": "maybe"}):
            self.refused("invalid_settings", Settings, **wrong)


class VectorTest(ContractTest):
    def setUp(self) -> None:
        self.model = Model("m", "embedding", "sha256:" + "0" * 64, "sha256:" + "0" * 64, 3)

    def look(self, *rows: object, count: int = 1, model: Model | None = None) -> list[Vector]:
        model = model or self.model
        return checked(model, Answer(model.digest, rows), count)

    def test_malformed(self) -> None:
        self.assertEqual(list(self.look([1, -127, 127])[0].parts), [1, -127, 127])
        for code, row in (
            ("vector_size_mismatch", [1, 2]), ("vector_size_mismatch", [1, 2, 3, 4]), ("vector_size_mismatch", None),
            ("vector_size_mismatch", "abc"), ("vector_not_whole_numbers", [1.0, 2, 3]),
            ("vector_not_whole_numbers", [float("nan"), 2, 3]), ("vector_not_whole_numbers", [True, 2, 3]),
            ("vector_out_of_range", [128, 0, 0]), ("vector_out_of_range", [0, -128, 0]), ("vector_empty", [0, 0, 0]),
        ):
            self.refused(code, self.look, row)
            self.refused(code, self.look, [1, 2, 3], row, count=2)
        self.refused("vector_count_mismatch", self.look, [1, 2, 3], count=2)
        self.refused("vector_count_mismatch", self.look, [1, 2, 3], [1, 2, 3])
        self.refused("model_changed", checked, self.model, Answer("sha256:" + "9" * 64, [[1, 2, 3]]), 1)

    def test_length(self) -> None:
        model = replace(self.model, normalization="l2")
        for good in ([127, 0, 0], [73, 73, 73], [-73, 74, -73]):
            self.look(good, model=model)
        for bad in ([1, 2, 3], [127, 127, 0], [120, 0, 0]):
            self.refused("vector_not_normalized", self.look, bad, model=model)

    def test_similarity(self) -> None:
        one, same, away, half = self.look([3, 0, 0], [9, 0, 0], [-3, 0, 0], [1, 1, 0], count=4)
        self.assertEqual([similarity(one, other) for other in (one, same, away)], [ONE, ONE, -ONE])
        self.assertIn(similarity(one, half), range(7071, 7501))
        held = Partition(vectors={"b": one, "a": same, "c": away, "d": half})
        self.assertEqual(held.nearest(one, 1, 10), [("a", ONE), ("b", ONE), ("d", similarity(half, one))])
        self.assertEqual([key for key, _ in held.nearest(one, ONE, 1)], ["a"])


class FusionTest(ContractTest):
    def setUp(self) -> None:
        self.world = World()
        self.corpus = self.world.corpus

    def key(self, path: str, name: str = "", repository: str = CORE) -> str:
        return next(key for key, chunk in sorted(self.corpus.chunks.items())
                    if (chunk.repository, chunk.path) == (repository, path) and name in chunk.text)

    def test_reciprocal(self) -> None:
        self.assertEqual(reciprocal([["a", "b"], ["b", "c"]], 60), [
            ("b", SCALE // 62 + SCALE // 61), ("a", SCALE // 61), ("c", SCALE // 62)])
        self.assertEqual([key for key, _ in reciprocal([["b"], ["a"]])], ["a", "b"])
        self.assertEqual(reciprocal([]), [])
        self.refused("repeated_passage", reciprocal, [["a", "a"]])
        self.refused("invalid_settings", reciprocal, [["a"]], 0)

    def choose(self, order: list[str], limit: int = 5, tokens: int = 10**6, per_source: int = 2) -> list[str]:
        return choose(order, self.corpus.chunks, limit=limit, tokens=tokens, per_source=per_source)

    def test_repeats_go(self) -> None:
        """The same words in one project once. In the other project they are evidence of their own."""
        first, copy, other = self.key("specs/seeds.md", "wiped"), self.key("docs/copy.md", "wiped"), self.key("docs/seeds.md", "wiped", OS)
        chunks = {**self.corpus.chunks}
        chunks[copy] = replace(chunks[copy], text=chunks[first].text.replace(" ", "\n  "))
        self.assertEqual(choose([first, copy, other], chunks, limit=5, tokens=10**6, per_source=2), [first, other])
        claim = replace(chunks[copy], evidence_class="claim")
        self.assertTrue(repeats(chunks[first], chunks[copy]))
        self.assertFalse(repeats(chunks[first], claim))

    def test_other_files_first(self) -> None:
        parts = [self.key("docs/long.md", f"load {number} ") for number in range(5)]
        crane = self.key("docs/crane.md", "swings")
        order = [*parts, crane]
        self.assertEqual(self.choose(order, limit=3), [parts[0], parts[1], crane])
        # With room left, those that waited come back, and in their own place.
        self.assertEqual(self.choose(order, limit=5), [*parts[:4], crane])
        self.assertEqual(self.choose(order, limit=3, per_source=9), parts[:3])

    def test_room(self) -> None:
        parts = [self.key("docs/long.md", f"load {number} ") for number in range(3)]
        sizes = [tokens_at_most(self.corpus.chunks[key]) for key in parts]
        self.assertEqual(self.choose(parts, tokens=sizes[0] + sizes[1]), parts[:2])
        self.assertEqual(self.choose(parts, tokens=sizes[0] + sizes[1] - 1), parts[:1])
        self.assertEqual(self.choose(parts, tokens=1), [])

    def test_the_token_count_is_never_too_low(self) -> None:
        pack = self.world.ask("What happens to seeds when the round closes?")
        text = self.world.service.export(self.world.reader, pack, "local_model", NOW)
        shown = text[text.index("["):]
        keys = [key for key, chunk in self.corpus.chunks.items()
                if any(row["citation"] == chunk.citation() for row in pack["payload"]["passages"])]
        self.assertGreaterEqual(sum(tokens_at_most(self.corpus.chunks[key]) for key in keys) + 4,
                                len(shown) - 5 * len(keys) * 12)

    def test_neighbours(self) -> None:
        source = MemorySource(CORE, {
            "Cargo.toml": '[package]\nname = "x"\n',
            "src/lib.rs": "pub fn alpha() -> u64 {\n    beta()\n}\n\npub fn beta() -> u64 {\n    7\n}\n",
        })
        index = build_index(source)
        world = World(files={CORE: {"Cargo.toml": source.blob(next(e.oid for e in source.entries if e.path == "Cargo.toml")).decode(),
                                    "src/lib.rs": "pub fn alpha() -> u64 {\n    beta()\n}\n\npub fn beta() -> u64 {\n    7\n}\n"}})
        corpus = world.corpus
        alpha, beta = (next(key for key, chunk in corpus.chunks.items() if chunk.name.endswith(name)) for name in ("alpha", "beta"))
        graph = Graph()
        graph.add(index)
        for held in graph.edges.values():
            for end in held:
                held[end] = "ambiguous", held[end][1]
        corpus.links.clear()

        def near(least: str = "ambiguous", classes: tuple[str, ...] = ("implementation",), limit: int = 2,
                 reach: set[str] | None = None) -> list[str]:
            return expand([alpha], corpus, graph, corpus.chunks if reach is None else reach, limit=limit, least=least, classes=classes)

        self.assertEqual(near(), [beta])
        self.assertEqual(near(least="resolved"), [])
        self.assertEqual(near(classes=("test",)), [])
        self.assertEqual(near(limit=0), [])
        self.assertEqual(near(reach={alpha}), [])
        graph.edges[alpha][beta] = "resolved", "f" * 40  # Read at another commit.
        self.assertEqual(near(), [])
        corpus.link(alpha, beta)
        self.assertEqual(near(least="resolved"), [beta])


class SearchTest(ContractTest):
    def test_other_words_are_found(self) -> None:
        world = World()
        self.assertEqual(places(world.ask(REWORDED, lexical_only=True)), [])
        pack = world.ask(REWORDED)
        self.assertEqual(places(pack)[0], "specs/limits.md")
        self.assertEqual(about(pack), ("fused", []))
        self.assertEqual([model["name"] for model in pack["payload"]["search"]["models"]], ["synthetic/words"])
        self.assertEqual(pack["payload"]["passages"][0]["treat_as"], "data")

    def test_modes(self) -> None:
        words = World(settings=replace(LOW, mode="lexical"))
        self.assertEqual(about(words.ask("How are seeds wiped?")), ("lexical", []))
        self.assertEqual(words.embedder.seen, [])
        only = World(settings=replace(LOW, mode="semantic")).ask("How are seeds wiped?")
        self.assertEqual({row["found_by"] for row in only["payload"]["passages"]}, {"semantic"})
        fused = World().ask("How are seeds wiped?")
        self.assertIn("lexical", {row["found_by"] for row in fused["payload"]["passages"]})

    def test_prefixes_and_the_same_answer_twice(self) -> None:
        world = World()
        first = world.ask(REWORDED)
        self.assertEqual(world.embedder.seen[-1], "query: " + REWORDED)
        self.assertTrue(all(text.startswith("passage: ") for text in world.embedder.seen[:-1]))
        count = len(world.embedder.seen)
        self.assertEqual(world.ask(REWORDED)["payload"], first["payload"])
        self.assertEqual(len(world.embedder.seen), count + 1)  # Only the question again.
        self.assertEqual(World().ask(REWORDED)["payload"], first["payload"])

    def test_abstains(self) -> None:
        world = World(settings=replace(LOW, least_similarity=6_000))
        self.assertEqual(places(world.ask("Who painted the harbour blue?")), [])
        # A code name that nothing readable holds is a missing source, however close the vectors are.
        self.assertEqual(places(World().ask("Does wipe_all_seeds wipe seeds when the round closes?")), [])

    def test_budget_and_limit(self) -> None:
        world = World(settings=replace(LOW, tokens=700))
        self.assertEqual(len(places(world.ask("What does the crane lift at the quay?"))), 1)
        self.assertEqual(len(places(World().ask("What does the crane lift at the quay?", limit=3))), 3)
        self.assertEqual(places(World(settings=replace(LOW, tokens=1)).ask("What does the crane lift at the quay?")), [])

    def test_neighbours_come_last(self) -> None:
        """A linked passage that no ranking found is added after the hits, if its class is on the list."""
        settings = replace(LOW, mode="semantic", least_similarity=3_000)
        world = World(settings=settings)
        self.assertEqual(set(places(world.ask(REWORDED))), {"specs/limits.md"})
        hit = next(key for key, chunk in world.corpus.chunks.items() if "vombat" in chunk.text)
        far = next(key for key, chunk in world.corpus.chunks.items() if chunk.path == "docs/crane.md")
        world.corpus.link(hit, far)
        self.assertEqual(set(places(world.ask(REWORDED))), {"specs/limits.md"})  # Documentation is not on the list.
        world.service.settings = replace(settings, neighbour_classes=("documentation",))
        rows = world.ask(REWORDED)["payload"]["passages"]
        self.assertEqual([(row["citation"]["path"], row["found_by"]) for row in rows[-2:]],
                         [("specs/limits.md", "semantic"), ("docs/crane.md", "graph")])

    def test_reranker_orders_and_nothing_else(self) -> None:
        text = "What does the crane lift at the quay?"
        plain = places(World().ask(text, limit=50))
        judge = Judge(lambda rows: list(range(len(rows))))
        world = World(reranker=judge, settings=replace(LOW, rerank_depth=3))
        pack = world.ask(text, limit=50)
        self.assertEqual(sorted(places(pack)), sorted(plain))
        self.assertEqual(len(judge.seen[0][1]), 3)
        self.assertEqual(pack["payload"]["passages"][0]["text"], judge.seen[0][1][2])
        self.assertEqual([model["role"] for model in pack["payload"]["search"]["models"]], ["embedding", "reranking"])
        level = World(reranker=Judge(lambda rows: [0] * len(rows)))
        self.assertEqual(level.ask(text)["payload"]["passages"], World().ask(text)["payload"]["passages"])

    def test_export_and_checked_answer(self) -> None:
        world = World()
        pack = world.ask(REWORDED)
        self.assertIn("vombat", world.service.export(world.reader, pack, "local_model", NOW))
        quote = "must stay below 7 units"
        good, bad = ({"statements": [{"text": text, "claims": kind, "citations": [{"passage": 0, "quote": quote}]}]}
                     for text, kind in (("The limit is 7 units.", "reported"), ("It is proven that 9 units are safe.", "verified")))
        self.assertEqual(check_answer(pack, good, actor=ACTOR, now=NOW)["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertIn("stronger_than_source", canonical(check_answer(pack, bad, actor=ACTOR, now=NOW)).decode())
        world.reader.withdraw(identity(CORE, "specs/limits.md"))
        self.refused("context_not_permitted", world.service.export, world.reader, pack, "local_model", NOW)


class DowngradeTest(ContractTest):
    def test_embedding_fails(self) -> None:
        text = "How are seeds wiped?"
        words = World(settings=replace(LOW, mode="lexical")).ask(text)["payload"]["passages"]
        for code, change in (
            ("embedding_vector_size_mismatch", lambda rows: [row[:-1] for row in rows]),
            ("embedding_vector_not_whole_numbers", lambda rows: [[float(part) for part in row] for row in rows]),
            ("embedding_vector_count_mismatch", lambda rows: rows[1:]),
            ("embedding_vector_empty", lambda rows: [[0] * len(row) for row in rows]),
            ("embedding_failed", lambda rows: 7),
        ):
            with self.subTest(code):
                world = World(Spy(change))
                pack = world.ask(text)
                self.assertEqual(about(pack), ("lexical", [code]))
                self.assertEqual(pack["payload"]["search"]["requested"], "fused")
                self.assertEqual(pack["payload"]["search"]["models"], [])
                self.assertEqual(pack["payload"]["passages"], words)
                self.assertEqual(len(world.service._vectors), 0)

    def test_provider_errors_carry_no_text(self) -> None:
        for error, code in ((Unavailable(SECRET), "embedding_unavailable"), (ValueError(SECRET), "embedding_failed")):
            world = World()
            world.embedder.fail = error
            pack = world.ask("How are seeds wiped?")
            self.assertEqual(about(pack), ("lexical", [code]))
            self.assertNotIn(SECRET, canonical(pack).decode())
            world.embedder.fail = None  # Back again: no downgrade is remembered.
            self.assertEqual(about(world.ask("How are seeds wiped?")), ("fused", []))

    def test_a_downgraded_search_abstains_like_words(self) -> None:
        world = World()
        world.embedder.fail = Unavailable()
        pack = world.ask(REWORDED)
        self.assertEqual((places(pack), about(pack)), ([], ("lexical", ["embedding_unavailable"])))

    def test_another_model_answers(self) -> None:
        world = World()
        world.ask(REWORDED)
        world.embedder.model = replace(world.embedder.model, build="sha256:" + "5" * 64)
        self.assertEqual(about(world.ask(REWORDED)), ("lexical", ["embedding_model_changed"]))
        self.assertEqual(len(world.service._vectors), 0)

    def test_reranking_fails(self) -> None:
        text = "How are seeds wiped?"
        plain = World().ask(text)["payload"]["passages"]
        for code, change in (
            ("reranking_score_count_mismatch", lambda rows: rows[1:]),
            ("reranking_score_not_a_whole_number", lambda rows: [0.5] * len(rows)),
            ("reranking_score_not_a_whole_number", lambda rows: [True] * len(rows)),
            ("reranking_score_not_a_whole_number", lambda rows: [1 << 60] * len(rows)),
        ):
            pack = World(reranker=Judge(change)).ask(text)
            self.assertEqual((about(pack), pack["payload"]["passages"]), (("fused", [code]), plain))
        judge = Judge()
        world = World(reranker=judge)
        judge.model = replace(judge.model, name="other")
        self.assertEqual(about(world.ask(text)), ("fused", ["reranking_model_changed"]))

    def test_no_room_for_vectors(self) -> None:
        world = World(settings=replace(LOW, vector_bytes=100))
        self.assertEqual(about(world.ask("How are seeds wiped?")), ("lexical", ["vectors_too_large"]))
        self.assertEqual(world.service.kept()["vector_bytes"], 0)
        self.assertEqual(world.embedder.seen, [])

    def test_partition_storage_is_bounded_before_the_provider_receives_text(self) -> None:
        from semantic_retrieval.vectors import Partition

        world = World()
        world.ask("How are seeds wiped?")
        [reader] = list(world.service._vectors)
        partition = world.service._vectors.get(reader)
        self.assertEqual(partition.size, Partition.estimate(len(partition.vectors), world.embedder.model.dimensions))
        bounded = World(settings=replace(LOW, vector_bytes=partition.size - 1))
        pack = bounded.ask("How are seeds wiped?")
        self.assertEqual(about(pack), ("lexical", ["vectors_too_large"]))
        self.assertEqual(bounded.embedder.seen, [])


class RightsTest(ContractTest):
    def held(self, world: World) -> set[str]:
        return {world.corpus.chunks[key].path for reader in world.service._vectors
                for key in (world.service._vectors.get(reader) or Partition()).vectors}

    def test_nothing_unreadable_reaches_a_model(self) -> None:
        judge = Judge()
        world = World(reranker=judge)
        pack = world.ask("What does the crane lift at the quay?", limit=50)
        self.assertNotIn(SECRET, " ".join(world.embedder.seen) + repr(judge.seen) + canonical(pack).decode())
        self.assertNotIn("docs/secret.md", self.held(world))

    def test_the_unreadable_changes_nothing(self) -> None:
        """Same question, with and without a barred file in the corpus: the same pack, scores and order."""
        text = "What does the crane lift at the quay?"
        world = World(reranker=Judge())
        without = World(reranker=Judge())
        without.corpus.drop([key for key, chunk in without.corpus.chunks.items() if chunk.path == "docs/secret.md"])
        self.assertEqual(world.ask(text, limit=50)["payload"], without.ask(text, limit=50)["payload"])

    def test_embedding_is_a_right_of_its_own(self) -> None:
        world = World()
        world.reader.refuse("embedding", identity(CORE, "specs/limits.md"))
        self.assertNotIn("specs/limits.md", places(world.ask(REWORDED)))
        self.assertNotIn("vombat", " ".join(text for text in world.embedder.seen if text.startswith("passage")))
        # The words may still be searched.
        self.assertIn("specs/limits.md", places(world.ask("Every vombat must stay below what?")))
        steps = [step for step in world.service.traces[-1]["payload"]["steps"] if step["boundary"] == "before_embedding"]
        self.assertEqual(steps[0]["sources"] - steps[0]["permitted"], 1)

    def test_no_rag_right_no_reranking(self) -> None:
        judge = Judge()
        world = World(reranker=judge)
        world.reader.refuse("rag", identity(CORE, "specs/seeds.md"))
        pack = world.ask("How are seeds wiped when the round closes?")
        self.assertNotIn("specs/seeds.md", places(pack))
        self.assertTrue(judge.seen)
        world.reader.allowed.clear()
        self.assertEqual(places(world.ask("How are seeds wiped when the round closes?")), [])

    def test_readers_share_no_vectors(self) -> None:
        world = World()
        world.ask(REWORDED)
        count = len(world.embedder.seen)
        other = Rights(world.everything)
        other.engine, other.principal = world.reader.engine, "worker:owner"
        world.ask(REWORDED, other)
        self.assertEqual(len(world.embedder.seen), 2 * count + sum(chunk.path == "docs/secret.md" for chunk in world.corpus.chunks.values()))
        self.assertEqual(len(world.service._vectors), 2)

    def test_withdrawal_removes_vectors(self) -> None:
        world = World()
        other = Rights(world.everything)
        other.engine, other.principal = world.reader.engine, "worker:owner"
        world.ask(REWORDED, other)
        world.ask(REWORDED)
        world.reader.withdraw(identity(CORE, "specs/limits.md"))
        self.assertNotIn("specs/limits.md", places(world.ask(REWORDED)))
        self.assertNotIn("specs/limits.md", self.held(world))
        self.assertEqual(len(world.service._vectors), 1)

    def test_withdrawal_and_then_words_only(self) -> None:
        world = World()
        world.ask(REWORDED)
        world.reader.withdraw(identity(CORE, "specs/limits.md"))
        world.ask("How are seeds wiped?", lexical_only=True)
        self.assertEqual(len(world.service._vectors), 0)

    def test_losing_everything(self) -> None:
        world = World()
        world.ask(REWORDED)
        for source in sorted(world.reader.allowed):
            world.reader.withdraw(source)
        world.ask(REWORDED)
        self.assertEqual(len(world.service._vectors), 0)

    def test_dropped_passages_leave_at_once(self) -> None:
        world = World()
        world.ask(REWORDED)
        used = world.service.kept()["vector_bytes"]
        world.corpus.drop([key for key, chunk in world.corpus.chunks.items() if chunk.path == "specs/limits.md"])
        self.assertNotIn("vombat", repr(sorted(world.service._vectors.get(next(iter(world.service._vectors))).vectors)))
        self.assertLess(world.service.kept()["vector_bytes"], used)

    def test_withdrawn_at_every_step(self) -> None:
        """Whenever it happens, the pack does not hold it, and no model reads it afterwards."""
        source = identity(CORE, "specs/limits.md")
        for boundary in ("before_search", "before_embedding", "before_reranking", "after_ranking", "before_context"):
            for operation in ("all", "embedding", "rag"):
                with self.subTest(boundary=boundary, operation=operation):
                    judge = Judge()
                    world = World(reranker=judge)
                    gone = list[bool]()

                    def watch(name: str, wanted: str = boundary, operation: str = operation, world: World = world,
                              gone: list[bool] = gone, judge: Judge = judge) -> None:
                        if name == wanted and not gone:
                            gone.append(True)
                            world.embedder.seen.clear()
                            judge.seen.clear()
                            if operation == "all":
                                world.reader.withdraw(source)
                            else:
                                world.reader.refuse(operation, source)

                    world.service.watch = watch
                    pack = world.ask(REWORDED)
                    self.assertTrue(gone)
                    if operation in ("all", "rag"):
                        self.assertNotIn("specs/limits.md", places(pack))
                        self.assertNotIn("vombat must", repr(judge.seen))
                    if operation in ("all", "embedding"):
                        self.assertNotIn("vombat must", " ".join(world.embedder.seen))

    def test_embedding_right_goes_while_the_vectors_are_compared(self) -> None:
        """The order already depends on that vector, so the search starts over without it."""
        judge = Judge()
        world = World(reranker=judge)

        def once() -> None:
            judge.before = lambda: None
            world.reader.refuse("embedding", identity(CORE, "specs/limits.md"))

        judge.before = once
        self.assertNotIn("specs/limits.md", places(world.ask(REWORDED)))
        steps = [step["boundary"] for step in world.service.traces[-1]["payload"]["steps"]]
        self.assertEqual(steps.count("before_search"), 2)

    def test_withdrawn_between_check_and_use(self) -> None:
        """The right is held while the model reads. If it went first, the search starts over."""
        for right in ("embedding", "rag"):
            judge = Judge()
            world = World(reranker=judge)
            calls = list[int]()

            def permitted(operation: str, identities: object, now: str, world: World = world, calls: list[int] = calls,
                          right: str = right) -> dict[str, str]:
                found = Rights.permitted(world.reader, operation, identities, now)
                if operation == right and not calls:
                    calls.append(1)
                    world.reader.refuse(right, identity(CORE, "specs/limits.md"))
                return found

            world.reader.permitted = permitted  # type: ignore[method-assign]
            self.assertNotIn("specs/limits.md", places(world.ask(REWORDED)))
            self.assertTrue(calls)
            self.assertNotIn("vombat must", " ".join(world.embedder.seen) if right == "embedding" else repr(judge.seen))


class QualityTest(ContractTest):
    def test_measures(self) -> None:
        self.assertEqual(gain([2, 1], [2, 1], 10), 1.0)
        self.assertAlmostEqual(gain([0, 2], [2], 10), 0.6309, places=3)
        self.assertEqual((gain([0, 0], [2], 10), gain([2], [], 10), gain([0, 2], [2], 1)), (0.0, 0.0, 0.0))

        def item(name: str, *expected: tuple[str, str, str, int]) -> Item:
            return Item(name, "t", "core", "direct", "test", "?", expected)

        def pack(*rows: tuple[str, str]) -> dict[str, object]:
            return {"payload": {"passages": [{"citation": {"repository": CORE, "path": path}, "text": text} for path, text in rows]}}

        good, second, none, loose = (item("a", (CORE, "x", "yes it is", 2)), item("b", (CORE, "x", "yes", 2), (CORE, "y", "also", 1)),
                                     item("c"), item("d"))
        packs = {"a": pack(("x", "yes\n it is"), ("x", "yes it is")), "b": pack(("z", "yes"), ("y", "also")), "c": pack(),
                 "d": pack(("x", "yes"))}
        self.assertEqual([grades(one, packs[one.id]) for one in (good, second)], [[2, 0], [0, 1]])
        found = summary([good, second, none, loose], lambda one: packs[one.id])
        self.assertEqual((found["recall_at_5"], found["mrr"], found["abstention_precision"], found["abstention_recall"]),
                         (0.75, 0.75, 1.0, 0.5))

    def test_practice_set(self) -> None:
        files, items = practice()
        tasks = {topic: {item.task for item in items if item.topic == topic} for topic in {item.topic for item in items}}
        self.assertEqual(set(tasks), {"zero_knowledge", "secure_aggregation", "federated_learning", "rust", "os_architecture",
                                      "privacy_accounting", "formal_verification"})
        self.assertTrue(all(found == {"direct", "reworded", "misleading", "unsupported"} for found in tasks.values()))
        texts = {"core": files["core"], "os": files["os"]}
        for want in (want for row in json.loads(PRACTICE.read_text())["questions"] for want in row["expected"]):
            self.assertIn(want["holds"], " ".join(texts[want["project"]][want["path"]].split()))
        self.assertEqual(len({item.text for item in items}), len(items))
        self.assertEqual({item.split for item in items}, {"tuning", "test"})
        self.assertTrue(all((item.task == "unsupported") == (not item.expected) for item in items))

    def test_calibration_sees_only_the_tuning_set(self) -> None:
        files, items = practice()
        tuning = [item for item in items if item.split == "tuning"]
        self.refused("tuning_set_only", calibrate, files, items)
        self.refused("tuning_set_only", sweep, files, [], "fused")
        least = calibrate(files, tuning)
        rows = {row["least_similarity"]: row["answered_without_source"] for row in sweep(files, tuning, "fused")}
        self.assertLessEqual(rows[least], rows[ONE])
        self.assertGreater(rows[least - 500], rows[ONE])

    def test_words_find_direct_questions_and_miss_reworded_ones(self) -> None:
        """Where the baseline stands today. A better vocabulary or model should change the second number."""
        files, items = practice()
        desk = Desk(files, "lexical")
        found = {task: summary([item for item in items if item.task == task], lambda item: desk.ask(item.text))
                 for task in ("direct", "reworded", "unsupported")}
        self.assertGreater(found["direct"]["recall_at_5"], 0.9)
        self.assertLess(found["reworded"]["recall_at_5"], 0.2)
        self.assertGreater(found["unsupported"]["abstention_recall"], 0.75)

    def test_all_ways_see_the_same_passages(self) -> None:
        files, _ = practice()
        steps = []
        for way in WAYS:
            desk = Desk(files, way)
            desk.ask("How is an update clipped?")
            steps.append(desk.service.traces[0]["payload"]["steps"][0])
        self.assertEqual(steps, [steps[0]] * len(WAYS))
        self.refused("unknown_way", Desk, files, "hosted")


class CalibratedRouting(ContractTest):
    def test_default_and_guarded_route_keep_lexical_eligibility(self) -> None:
        from semantic_retrieval import Settings

        self.assertEqual(Settings().mode, "lexical")
        world = World(settings=replace(LOW, lexical_anchor=True))
        denied = world.ask(REWORDED)
        self.assertEqual(places(denied), [])
        self.assertEqual(about(denied), ("lexical", ["lexical_anchor_missing"]))
        self.assertEqual(world.embedder.seen, [])
        asked = "How are seeds wiped?"
        lexical = world.ask(asked, lexical_only=True)
        guarded = world.ask(asked)
        self.assertEqual(sorted(places(lexical)), sorted(places(guarded)))

    def test_character_budget_cannot_change_guarded_context(self) -> None:
        world = World(settings=replace(LOW, lexical_anchor=True))
        asked = "What does the crane lift at the quay?"
        past = world.ask(asked, lexical_only=True, max_characters=50)
        guarded = world.ask(asked, max_characters=50)
        self.assertEqual(past["payload"]["passages"], guarded["payload"]["passages"])
        self.assertEqual(about(guarded), ("lexical", ["lexical_context_budget"]))
        self.assertEqual(world.embedder.seen, [])

    def test_family_split_and_near_duplicate_guard(self) -> None:
        from semantic_retrieval.families import check_split, suites

        bundle = suites(235)
        tuning, test = (bundle[name][1] for name in ("tuning", "test"))
        self.assertEqual((len(tuning), len(test)), (50, 50))
        self.assertEqual(len({item.topic for item in test}), 10)
        self.refused("overlapping_wording", check_split, tuning, [replace(test[0], text=tuning[0].text)])

    def test_matched_gate_does_not_trade_off_an_unsupported_context(self) -> None:
        from semantic_retrieval.quality import paired_safety

        allowed = Item("a:case", "topic", "core", "missing", "test", "?", ())
        old = {"a:case": {"payload": {"passages": []}}}
        new = {"a:case": {"payload": {"passages": [{"citation": {"repository": CORE, "path": "x"}, "text": "x"}]}}}
        result = paired_safety([allowed], old, new)
        self.assertEqual(result["decision"], "candidate_rejected")
        self.assertEqual(result["introduced_unsupported_contexts"], 1)


class PinnedRanking(ContractTest):
    def test_guarded_character_fallback_keeps_the_counterevidence_requirement(self) -> None:
        from semantic_retrieval import Hints, Pin

        world = World(settings=replace(LOW, lexical_anchor=True), files={CORE: {
            "one.md": "# Crane\n\nThe crane lifts loads at the quay.\n",
            "opposite.md": "# Review\n\nThe crane report disputes lifts at the quay.\n",
        }})
        selected = {row.path: Pin.of(row) for row in world.corpus.chunks.values()}
        world.service.hints = Hints(counterevidence=((selected["one.md"], selected["opposite.md"]),))
        asked = "What does the crane lift at the quay?"
        room = max(len(row.text) for row in world.corpus.chunks.values())
        self.assertEqual(len(places(world.ask(asked, limit=2, max_characters=room, lexical_only=True))), 1)
        guarded = world.ask(asked, limit=2, max_characters=room)
        self.assertEqual((places(guarded), about(guarded)), ([], ("lexical", ["lexical_context_budget"])))
        self.assertEqual(world.embedder.seen, [])

    def test_embedding_failure_does_not_drop_required_counterevidence(self) -> None:
        from semantic_retrieval import Hints, Pin

        world = World(files={CORE: {"one.md": "# Crane\n\nThe crane lifts loads at the quay.\n",
                                    "opposite.md": "# Review\n\nThe independent report disputes the lift.\n"}})
        selected = {row.path: Pin.of(row) for row in world.corpus.chunks.values()}
        world.service.hints = Hints(counterevidence=((selected["one.md"], selected["opposite.md"]),))
        world.embedder.fail = Unavailable()
        pack = world.ask("What does the crane lift at the quay?", limit=1)
        self.assertEqual((places(pack), about(pack)), ([], ("lexical", ["embedding_unavailable"])))

    def test_exact_name_precedes_reviewed_neighbours_and_old_pins_are_ignored(self) -> None:
        from semantic_retrieval import Hints, Pin

        world = World(files={CORE: {"src/lib.rs": "pub fn checked_total() {}\npub fn proposed_total() {}\n"}})
        chunks = world.corpus.chunks
        exact, other = (next(key for key, row in chunks.items() if row.name.endswith("::" + symbol))
                        for symbol in ("checked_total", "proposed_total"))
        review = Pin.of(chunks[other])
        order, _ = Hints({review: "reviewed"}).order("Find checked_total", [other, exact], chunks, set(chunks))
        self.assertEqual(order, [exact, other])
        old = replace(review, commit="f" * 40)
        order, _ = Hints({old: "reviewed"}).order("Find it", [exact, other], chunks, set(chunks))
        self.assertEqual(order, [exact, other])

    def test_a_pinned_counterpart_is_exported_only_with_rights_and_room(self) -> None:
        from semantic_retrieval import Hints, Pin

        files = {CORE: {"one.md": "# Crane\n\nThe crane lifts loads at the quay.\n",
                        "opposite.md": "# Review\n\nThe independent report disputes the lift.\n"}}
        world = World(files=files)
        selected = {row.path: Pin.of(row) for row in world.corpus.chunks.values()}
        world.service.hints = Hints(counterevidence=((selected["one.md"], selected["opposite.md"]),))
        question = "What does the crane lift at the quay?"
        self.assertEqual(set(places(world.ask(question, limit=2))), set(selected))
        self.assertEqual(places(world.ask(question, limit=1)), [])
        self.assertEqual(places(world.ask(question, limit=2, max_characters=35)), [])
        world.reader.refuse("retrieval", selected["opposite.md"].source)
        world.embedder.seen.clear()
        self.assertEqual(places(world.ask(question, limit=2)), ["one.md"])
        self.assertFalse(any("independent report" in text for text in world.embedder.seen))


if __name__ == "__main__":
    unittest.main()
