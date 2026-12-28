"""A word list for questions in other words (#17): only for words that nothing readable holds."""

import random
import tempfile
import unittest
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path

from support import ContractTest

from fzkml_common import Record
from retrieval import Query, Service, alike
from retrieval.benchmark import ACTOR, CANARY, CORE, NOW, Desk, Grants, World, measure
from retrieval.postings import Indexed, Postings
from retrieval.rank import Statistics, counted, coverage, select, tokens, weigh

LIST = alike.alike([["ceiling", "below", "most"], ["ceiling", "roof"], ["apply", "stays"]])


class ListTest(ContractTest):
    def test_groups(self) -> None:
        self.assertEqual(LIST["ceiling"], ("below", "most", "roof"))
        self.assertEqual(LIST["roof"], ("ceiling",))  # Not the words of the other group.
        self.assertEqual(LIST["apply"], ("stay",))
        self.assertEqual(alike.alike([["alone"]]), {"alone": ()})

    def test_the_shipped_list(self) -> None:
        words = alike.load()
        self.assertIn("below", words["limit"])
        self.assertTrue(all(word in words[other] for word, others in words.items() for other in others))

    def test_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "list.json"
            for text in ("", "[]", "{}", '{"groups": 3}', '{"groups": [[1]]}', '{"groups": [3]}'):
                path.write_text(text)
                self.refused("malformed_word_list", alike.load, path)


class SearchTest(ContractTest):
    def setUp(self) -> None:
        self.desk = Desk(World(60), "r1")
        self.pins = {name: source.commit for name, source in self.desk.sources.items()}

    def ask(self, text: str, words: dict[str, tuple[str, ...]] = LIST, indexed: bool = True, access: Grants | None = None) -> Record:
        service = Service(self.desk.corpus, self.desk.service.refs, ACTOR, alike=words, indexed=indexed)
        return service.retrieve(access or self.desk.access, Query(text, self.pins), NOW)

    def rule(self) -> str:
        chunk = next(chunk for chunk in self.desk.corpus.chunks.values() if chunk.path == "specs/rule1.md")
        return chunk.text.split("Every ")[1].split()[0]

    def test_other_words(self) -> None:
        text = f"Which ceiling applies to {self.rule()}?"
        self.assertEqual(self.ask(text, {})["payload"]["passages"], [])
        found = self.ask(text)["payload"]["passages"]
        self.assertEqual(found[0]["citation"]["path"], "specs/rule1.md")
        self.assertEqual(self.ask(text, indexed=False)["payload"]["passages"], found)

    def test_words_that_occur_keep_their_meaning(self) -> None:
        """``below`` is in the corpus, so its group changes nothing, not even a score."""
        for text in (f"What must every {self.rule()} stay below?", "early share", "What must happen first?"):
            self.assertEqual(self.ask(text)["payload"], self.ask(text, {})["payload"])

    def test_no_subject_no_answer(self) -> None:
        self.assertEqual(self.ask("Which ceiling applies to zorkquux?")["payload"]["passages"], [])
        self.assertEqual(self.ask("Does ceiling_of_share limit the share?")["payload"]["passages"], [])

    def test_a_stand_in_never_makes_a_match(self) -> None:
        view = Statistics(self.desk.corpus, sorted(self.desk.corpus.chunks), ["ceil", *tokens("ceiling zork")], LIST)
        self.assertEqual(view.scores(), {})
        subject = self.rule()
        terms = tokens(f"ceiling {subject}")
        view = Statistics(self.desk.corpus, sorted(self.desk.corpus.chunks), terms, LIST)
        self.assertEqual(len(view.scores()), 1)  # Every rule says "below", and one of them names the subject.
        self.assertEqual(view.frequency[terms[0]], 1)

    def test_an_unreadable_file_changes_nothing(self) -> None:
        """Whether a word is unseen depends on this reader's passages alone."""
        secret = next(chunk for chunk in self.desk.corpus.chunks.values() if chunk.path == "src/secret.rs")
        self.desk.corpus.put(replace(secret, id="hidden", text=f"{CANARY} ceiling applies here"))
        text = f"Which ceiling applies to {self.rule()}?"
        barred = self.ask(text)["payload"]
        self.assertTrue(barred["passages"])
        self.desk.corpus.drop(["hidden"])
        self.assertEqual(self.ask(text)["payload"], barred)

    def test_index_and_reading_all_agree(self) -> None:
        draw, corpus = random.Random(5), self.desk.corpus
        everything, words = sorted(corpus.chunks), alike.load()
        used = 0
        for _ in range(300):
            keys = draw.sample(everything, draw.choice([1, 9, 60, len(everything)]))
            postings = Postings()
            for key in keys:
                postings.add(corpus.chunks[key], counted(corpus, key))
            text = " ".join(draw.sample("limit threshold cap apply employ quota tiny".split(), 2) + draw.sample("clip share below stay used early".split(), 2))
            terms = tokens(text)
            slow, fast = Statistics(corpus, keys, terms, words), Indexed(postings, terms, weigh, words)
            used += bool(fast.others)
            self.assertEqual({term: slow.weight(term) for term in terms}, {term: fast.weight(term) for term in terms})
            self.assertEqual(slow.scores(), fast.scores())
            within: Collection[str] = set(keys)
            order = select(corpus, slow, within, text, limit=5)
            self.assertEqual(order, select(corpus, fast, postings.slots, text, limit=5))
            self.assertEqual([coverage(slow, row[0], terms) for row in order], [coverage(fast, row[0], terms) for row in order])
        self.assertGreater(used, 50)

    def test_withdrawal_reaches_the_stand_ins(self) -> None:
        text = f"Which ceiling applies to {self.rule()}?"
        service = Service(self.desk.corpus, self.desk.service.refs, ACTOR, alike=LIST)
        self.assertTrue(service.retrieve(self.desk.access, Query(text, self.pins), NOW)["payload"]["passages"])
        source = self.desk.identity[CORE, "specs/rule1.md"]
        self.desk.access.withdraw(source)
        pack = service.retrieve(self.desk.access, Query(text, self.pins), NOW)
        self.assertNotIn(source, {row["source"] for row in pack["payload"]["passages"]})

    def test_benchmark(self) -> None:
        plain, helped = measure(200), measure(200, alike=True)
        self.assertEqual(plain["kinds"]["other_words"]["right"], 0)
        self.assertEqual({kind: row["asked"] - row["right"] for kind, row in helped["kinds"].items()},
                         dict.fromkeys(helped["kinds"], 0))
        self.assertEqual((helped["citations_wrong"], helped["leaks"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
