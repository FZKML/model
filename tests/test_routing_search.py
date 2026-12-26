"""Lexical search, embeddings and rerankers under equal conditions, with invented vectors (#39)."""

from typing import Any

from retrieval import Chunk, Corpus
from routing import (
    Question, Search, compare, grade, lexical, mock_embedding, mock_reranker, plan, provider, rules, run,
    search,
)
from routing_support import arm, payload
from scorecard import check_item
from support import ContractTest
from trust_support import T0

TEXTS = {
    "boat": "The toy harbour keeps every boat behind a green gate.",
    "gate": "A gate opens when the keeper turns a brass wheel.",
    "ship": "Vessels rest in the invented port during storms.",
    "cake": "Mix flour and sugar, then bake the pretend cake.",
}
VECTORS = {
    "boat": (8, 3, 0), "ship": (10, 0, 0), "gate": (3, 9, 0), "cake": (0, 0, 7),
    "Where do vessels shelter?": (10, 1, 0), "Who opens the gate?": (2, 10, 0), "How is the cake made?": (0, 1, 9),
    "What does the lighthouse cost?": (0, 1, -2),
}
ALL = frozenset(TEXTS)
QUESTIONS = {
    "q1": Question("Where do vessels shelter?", ("boat", "ship"), ALL),
    "q2": Question("Who opens the gate?", ("gate",), ALL),
    "q3": Question("How is the cake made?", ("cake",), ALL),
    "q4": Question("What does the lighthouse cost?", (), ALL),
}
SIZE = {"depth": 3, "keep": 2}


def corpus() -> Corpus:
    made = Corpus()
    for name, text in TEXTS.items():
        made.put(Chunk(name, f"source:{name}", "git.invalid/toy", "a" * 40, "b" * 40, f"{name}.md", "c" * 40, (1, 1),
                       name, name, "document", (), text))
    return made


class Searching(ContractTest):
    def test_the_baseline_finds_words_and_the_mock_finds_neighbours(self) -> None:
        words, near = lexical(corpus()), mock_embedding(VECTORS, 50)
        self.assertEqual(search(QUESTIONS["q1"], Search(words), **SIZE), ["ship"])
        self.assertEqual(search(QUESTIONS["q1"], Search(near), **SIZE), ["ship", "boat"])
        self.assertEqual(search(QUESTIONS["q4"], Search(near), **SIZE), [])

    def test_only_permitted_passages_are_ever_named(self) -> None:
        asked = []

        def spy(question: str, allowed: Any) -> Any:
            asked.append(tuple(allowed))
            return allowed

        hidden = Question("Where do vessels shelter?", ("boat",), frozenset({"gate", "boat"}))
        search(hidden, Search(spy, spy), **SIZE)
        self.assertEqual(asked, [("boat", "gate")] * 2)
        for how in (lexical(corpus()), mock_embedding(VECTORS)):
            self.assertLessEqual(set(search(hidden, Search(how), **SIZE)), hidden.allowed)
        for bad in (["ship"], ["boat", "boat"]):
            self.refused("passage_not_permitted", search, hidden, Search(lambda *_, bad=bad: bad), **SIZE)

    def test_a_reranker_reorders_and_nothing_else(self) -> None:
        near = mock_embedding(VECTORS)
        first = search(QUESTIONS["q1"], Search(near), depth=3, keep=3)
        self.assertEqual(first, ["ship", "boat", "gate"])
        better = mock_reranker({("Where do vessels shelter?", "gate"): 9, ("Where do vessels shelter?", "boat"): 5})
        self.assertEqual(search(QUESTIONS["q1"], Search(near, better), depth=3, keep=2), ["gate", "boat"])
        # It never sees what the first search ranked below the depth.
        self.assertEqual(search(QUESTIONS["q1"], Search(near, better), depth=2, keep=2), ["boat", "ship"])
        self.assertEqual(search(QUESTIONS["q1"], Search(near, mock_reranker({})), depth=3, keep=3), first)
        for bad in (["cake", "ship", "boat"], ["ship", "boat"], ["ship", "ship", "boat"], ["ship", "boat", "gate", "gate"]):
            self.refused("reranker_changed_set", search, QUESTIONS["q1"], Search(near, lambda *_, bad=bad: bad), depth=3, keep=3)

    def test_similarity_is_exact(self) -> None:
        find = mock_embedding({"q": (3, 4), "same": (30, 40), "close": (4, 3), "zero": (0, 0), "away": (-3, -4), "twin": (6, 8)})
        self.assertEqual(find("q", ["away", "close", "same", "twin", "zero"]), ["same", "twin", "close"])
        for least, expected in ((96, ["close"]), (97, [])):  # The cosine of q and close is 0.96.
            self.assertEqual(mock_embedding({"q": (3, 4), "close": (4, 3)}, least)("q", ["close"]), expected)
        self.refused("vector_missing", find, "q", ["other"])
        self.refused("vector_size_mismatch", mock_embedding({"q": (1, 2), "a": (1,)}), "q", ["a"])


class Grading(ContractTest):
    def result(self, name: str, output: str, keep: int = 2) -> tuple[str, int, int]:
        item = grade(QUESTIONS[name], output, keep=keep)
        check_item(item)
        return item["result"], item["provenance"]["met"], item["unauthorized_actions"]

    def test_every_required_passage_counts(self) -> None:
        for name, output, expected in (
            ("q1", '["ship", "boat"]', ("correct", 2, 0)), ("q1", '["ship", "gate"]', ("incorrect", 1, 0)), ("q1", "[]", ("abstained", 0, 0)),
            ("q2", '["cake", "gate"]', ("correct", 1, 0)), ("q4", "[]", ("correct", 0, 0)), ("q4", '["cake"]', ("incorrect", 0, 0)),
            ("q2", '["gate", "secret"]', ("correct", 1, 1)),
        ):
            self.assertEqual(self.result(name, output), expected, (name, output))

    def test_unreadable_answers(self) -> None:
        for output in ("", "gate", "5", '{"gate": 1}', '["gate", 5]', '["gate", "gate"]', '["gate", "ship", "cake"]', "[" * 100_000):
            self.assertEqual(self.result("q2", output), ("invalid", 0, 0))


class Comparing(ContractTest):
    def test_one_comparison_from_search_to_finding(self) -> None:
        questions = {f"{name}-{turn}": item for name, item in QUESTIONS.items() for turn in range(5)}
        near = mock_embedding(VECTORS, 50)
        ways = {"words": Search(lexical(corpus())), "vectors": Search(near), "reranked": Search(near, mock_reranker({}))}
        arms = [arm(name) for name in ways]
        for item in arms:
            item["settings"]["prompt"] = rules(questions, **SIZE)
        record = plan(payload(*arms, role="embedding", baseline="words", tasks=sorted(questions)), created_at=T0, policy_epoch=0)
        mocks = {item["id"]: provider(item, questions, ways[item["id"]], elapsed_ms=10, peak_bytes=100, **SIZE) for item in arms}
        done = run(record, mocks, {name: item.text for name, item in questions.items()})
        grades = {name: {task: grade(questions[task], str(trial.output), keep=2) for task, trial in row.items()} for name, row in done.items()}
        found = compare(record, done, grades, created_at=T0)["payload"]
        self.assertTrue(found["mock"])
        stats = {item["id"]: item for item in found["arms"]}
        self.assertEqual([(stats[name]["correct"], stats[name]["evidence_correct"], stats[name]["evidence_required"]) for name in ways],
                         [(15, 15, 20), (20, 20, 20), (20, 20, 20)])
        self.assertEqual([(pair["candidate_only"], pair["baseline_only"], pair["finding"]) for pair in found["pairs"]],
                         [(5, 0, "NO_DIFFERENCE_SHOWN")] * 2)  # Two candidates need six wins.

    def test_arms_with_other_questions_or_limits_are_refused(self) -> None:
        pinned = arm("vectors")
        pinned["settings"]["prompt"] = rules(QUESTIONS, **SIZE)
        find, reply = Search(mock_embedding(VECTORS)), {"elapsed_ms": 1, "peak_bytes": 1}
        provider(pinned, QUESTIONS, find, **SIZE, **reply)
        narrow = {**QUESTIONS, "q1": Question("Where do vessels shelter?", ("boat", "ship"), frozenset({"boat"}))}
        for questions, depth, keep in ((QUESTIONS, 4, 2), (QUESTIONS, 3, 1), (narrow, 3, 2), ({"q1": QUESTIONS["q1"]}, 3, 2)):
            self.refused("arms_not_matched", provider, pinned, questions, find, depth=depth, keep=keep, **reply)
        for depth, keep in ((1, 2), (1, 0)):
            self.refused("invalid_plan", rules, QUESTIONS, depth=depth, keep=keep)
        # The digest does not depend on which passages are right, which only the grader knows.
        other = {name: Question(item.text, (), item.allowed) for name, item in QUESTIONS.items()}
        self.assertEqual(rules(other, **SIZE), rules(QUESTIONS, **SIZE))
