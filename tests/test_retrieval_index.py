"""The inverted index answers exactly as reading every passage did (#159), and forgets in time."""

import random
import unittest
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

import retrieval_oracle as oracle
from support import ContractTest

from fzkml_common import ContractError, canonical, sha256
from repo_index import RefTracker
from repo_index import build as build_index
from retrieval import Chunk, Corpus, Query, Service
from retrieval.benchmark import ACTOR, CANARY, CORE, NOW, OS, Desk, Grants, World
from retrieval.bounded import Bounded
from retrieval.corpus import MAX_LINES
from retrieval.postings import Indexed, Postings, last_part
from retrieval.rank import Statistics, counted, coverage, rank, select, weigh
from retrieval.service import Limits

LATER = "2031-01-01T00:00:00Z"
SEEDS, QUESTIONS = 5, 200
EVERYDAY = ["clip", "scale", "fold", "share", "gradient", "proof", "early", "late", "outer", "used", "the", "units", "must", "stay", "below", "kernel", "copy"]


class BoundedTest(ContractTest):
    def test_oldest_use_goes_first(self) -> None:
        held: Bounded[str, int] = Bounded(2, 100)
        held.put("a", 1, 10)
        held.put("b", 2, 10)
        self.assertEqual(held.get("a"), 1)
        held.put("c", 3, 10)
        self.assertEqual((list(held), held.used, held.evicted), (["a", "c"], 20, 1))
        self.assertIsNone(held.get("b"))

    def test_bytes_are_a_limit_too(self) -> None:
        held: Bounded[str, int] = Bounded(10, 100)
        for name in "abcd":
            held.put(name, 0, 40)
        self.assertEqual((list(held), held.used), (["c", "d"], 80))
        self.assertTrue(held.put("c", 0, 100))
        self.assertEqual((list(held), held.used), (["c"], 100))
        self.assertFalse(held.put("c", 0, 101))
        self.assertEqual((list(held), held.used), ([], 0))
        self.assertFalse(Bounded[str, int](0, 100).put("a", 0, 1))

    def test_replacing_and_dropping_gives_the_room_back(self) -> None:
        held: Bounded[str, int] = Bounded(10, 100)
        held.put("a", 1, 60)
        held.put("a", 2, 30)
        self.assertEqual((held.get("a"), held.used, held.evicted), (2, 30, 0))
        held.discard(lambda key: key == "a")
        self.assertEqual((len(held), held.used, held.pop("a")), (0, 0, None))
        self.refused("invalid_limit", Bounded, -1, 1)
        self.refused("invalid_limit", Bounded, 1, -1)


def shape(postings: Postings) -> object:
    """What an index says, without the numbers of its slots."""
    terms = {
        term: {postings.keys[entry >> 32]: entry & 0xFFFFFFFF for entry in found}
        for term, found in postings.terms.items()
    }
    lengths = {key: postings.lengths[slot] for key, slot in postings.slots.items()}
    return terms, lengths, postings.named, postings.words, postings.entries


class PostingsTest(ContractTest):
    def setUp(self) -> None:
        self.corpus = Desk(World(60), "r1").corpus

    def build(self, keys: list[str]) -> Postings:
        postings = Postings()
        for key in keys:
            postings.add(self.corpus.chunks[key], counted(self.corpus, key))
        return postings

    def test_step_by_step_equals_building_again(self) -> None:
        draw = random.Random(3)
        everything = sorted(self.corpus.chunks)
        postings, inside = Postings(), set[str]()
        for step in range(400):
            key = draw.choice(everything)
            change = postings.remove if key in inside else postings.add
            change(self.corpus.chunks[key], counted(self.corpus, key))
            inside ^= {key}
            if step % 40 == 39:
                self.assertEqual(shape(postings), shape(self.build(sorted(inside))))
        for key in sorted(inside):
            postings.remove(self.corpus.chunks[key], counted(self.corpus, key))
        self.assertEqual(shape(postings), shape(Postings()))
        self.assertNotIn(everything[0], "".join(postings.keys))
        self.assertTrue(postings.worn)

    def test_budget_is_checked_before_postings_are_allocated(self) -> None:
        [key, *_] = sorted(self.corpus.chunks)
        chunk, words = self.corpus.chunks[key], counted(self.corpus, key)
        postings = Postings()
        price = self.build([key]).size
        self.assertFalse(postings.add_within(chunk, words, price - 1))
        self.assertEqual(shape(postings), shape(Postings()))
        self.assertTrue(postings.add_within(chunk, words, price))
        self.assertEqual(shape(postings), shape(self.build([key])))

    def test_same_numbers_as_reading_everything(self) -> None:
        keys = sorted(self.corpus.chunks)[::2]
        terms = ["clip", "used", "gradient", "nowhere", "used"]
        left, right = Statistics(self.corpus, keys, terms), Indexed(self.build(keys), terms, weigh)
        self.assertEqual({term: left.weight(term) for term in terms}, {term: right.weight(term) for term in terms})
        self.assertEqual(left.scores(), right.scores())
        self.assertEqual({key: set(left.present(key)) for key in keys}, {key: set(right.present(key)) for key in keys})
        self.assertEqual(list(right.present("unknown")), [])

    def test_last_part(self) -> None:
        self.assertEqual([last_part(name) for name in ("a::b", "a.b::c", "a.b.c", "one", "::x", "")],
                         ["b", "c", "c", "one", "x", ""])

    def test_empty(self) -> None:
        empty = Indexed(Postings(), ["word"], weigh)
        self.assertEqual((empty.scores(), empty.weight("word")), ({}, weigh(0, 0)))
        self.assertEqual(select(self.corpus, empty, set(), "word", limit=5), [])


class Pair:
    """Run the same live boundaries with a scan and with the permission-scoped index."""

    def __init__(self, seed: int, limits: Limits) -> None:
        self.world = World(40, seed)
        self.desks = [Desk(self.world, "r1"), Desk(self.world, "r1")]
        old, new = self.desks
        old.service = Service(old.corpus, old.service.refs, ACTOR, limits=limits, indexed=False)
        new.service = Service(new.corpus, new.service.refs, ACTOR, limits=limits)
        known = sorted(old.access.allowed)
        self.readers = [[desk.access, Grants(known[::2]), Grants(known[1::3])] for desk in self.desks]
        for group in self.readers:
            group[1].principal, group[2].purpose = "worker:second", "publication"
            for one in group[1:]:
                one.engine = group[0].engine  # One policy epoch for all, as with the real engine.
        self.now = NOW

    def both(self, change: Callable[[Desk], None]) -> None:
        for desk in self.desks:
            change(desk)

    def compare(self, case: unittest.TestCase, query: Query, reader: int, drop: tuple[int, str] | None) -> bool:
        """``drop``: withdraw this source at this boundary, while the question is being answered."""
        packs = []
        for desk, group in zip(self.desks, self.readers, strict=True):
            calls = Counter[str]()

            def watch(boundary: str, access: Grants = group[reader], calls: Counter[str] = calls) -> None:
                calls["all"] += 1
                if drop and calls["all"] == drop[0]:
                    access.withdraw(drop[1])

            desk.service.watch = watch
            packs.append(desk.service.retrieve(group[reader], query, self.now))
            shown = {row["source"] for row in packs[-1]["payload"]["passages"]}
            case.assertLessEqual(shown, group[reader].allowed)
        case.assertEqual(packs[0], packs[1])
        case.assertEqual(self.desks[0].service.traces[-1], self.desks[1].service.traces[-1])
        return bool(packs[0]["payload"]["passages"])


def disturb(pair: Pair, draw: random.Random, serial: int) -> str:
    """One change of rights, time or content, the same in both worlds."""
    kind = draw.choice(["grant", "withdraw", "claim", "lapse", "rename", "drop", "link", "time"])
    corpus = pair.desks[0].corpus
    key = draw.choice(sorted(corpus.chunks))
    chunk = corpus.chunks[key]
    reader = draw.randrange(3)
    if kind == "grant":
        for group in pair.readers:
            group[reader].allowed.add(chunk.identity)
            group[reader].engine.store.epoch += 1
    elif kind == "withdraw":
        for group in pair.readers:
            group[reader].withdraw(chunk.identity)
    elif kind in ("claim", "lapse"):
        ends = {"expires_at": LATER} if kind == "claim" else {"policy_epoch": pair.readers[0][0].epoch}
        new = replace(chunk, id=f"claim-{serial}", symbol=f"claim-{serial}", evidence_class="claim",
                      text=chunk.text + f" Statement {serial}.", **ends)
        pair.both(lambda desk: desk.corpus.put(new))
        pair.both(lambda desk: desk.corpus.link(new.id, key))
    elif kind == "rename":
        moved = replace(chunk, id=f"{key}-moved-{serial}", path=f"moved/{serial}.rs", name=f"moved::{chunk.name}")
        pair.both(lambda desk: desk.corpus.drop([key]))
        pair.both(lambda desk: desk.corpus.put(moved))
    elif kind == "drop":
        pair.both(lambda desk: desk.corpus.drop([key]))
    elif kind == "link":
        other = draw.choice(sorted(corpus.chunks))
        pair.both(lambda desk: desk.corpus.link(key, other))
    else:
        pair.now = draw.choice([NOW, LATER])
    return kind


def wording(pair: Pair, draw: random.Random) -> str:
    chunk = pair.desks[0].corpus.chunks[draw.choice(sorted(pair.desks[0].corpus.chunks))]
    return draw.choice([
        draw.choice(pair.world.questions).text,
        f"Where is {chunk.name} defined?",
        f"Where is {chunk.name.split('::')[-1]} used?",
        " ".join(draw.sample(EVERYDAY, draw.randint(1, 4))),
        " ".join(draw.sample(chunk.text.split(), min(3, len(chunk.text.split())))) or "nothing",
        f"zork{draw.randrange(1000)} quux",
    ])


class SameAnswersTest(ContractTest):
    def walk(self, seed: int, questions: int, limits: Limits) -> tuple[Pair, Counter[str]]:
        pair, draw, seen = Pair(seed, limits), random.Random(seed), Counter[str]()
        pins = {name: source.commit for name, source in pair.desks[0].sources.items()}
        asked: list[Query] = []
        for number in range(questions):
            if number % 4 == 3:
                seen[disturb(pair, draw, number)] += 1
            scope = draw.choice([pins, pins, pins, {CORE: pins[CORE]}, {OS: pins[OS]}, {CORE: "main", OS: "other"}])
            query = Query(wording(pair, draw), scope, limit=draw.choice([1, 5, 5, 12]), lexical_only=draw.random() < 0.2)
            if asked and draw.random() < 0.25:
                query = draw.choice(asked[-10:])
            asked.append(query)
            reader, drop = draw.randrange(3), None
            if draw.random() < 0.15:
                known = sorted(pair.readers[0][reader].allowed)
                drop = draw.randint(1, 3), draw.choice(known) if known else "source:none"
                seen["mid_query"] += 1
            with self.subTest(seed=seed, number=number):
                seen["answered" if pair.compare(self, query, reader, drop) else "abstained"] += 1
        return pair, seen

    def test_a_thousand_questions(self) -> None:
        total = Counter[str]()
        for seed in range(SEEDS):
            total += self.walk(seed, QUESTIONS, Limits())[1]
        self.assertEqual(total["answered"] + total["abstained"], 1000)
        self.assertGreater(min(total["answered"], total["abstained"]), 200)
        for kind in ("grant", "withdraw", "claim", "lapse", "rename", "drop", "link", "time", "mid_query"):
            self.assertGreater(total[kind], 10, kind)

    def test_limits_change_no_answer(self) -> None:
        for limits in (
            Limits(rankings=0), Limits(rankings=2, indexes=1), Limits(index_bytes=2000), Limits(indexes=0),
            Limits(index_bytes=60_000), Limits(ranking_bytes=1500),
        ):
            with self.subTest(limits=limits):
                pair, _ = self.walk(11, 60, limits)
                kept = pair.desks[1].service.kept()
                self.assertLessEqual(kept["rankings"], limits.rankings)
                self.assertLessEqual(kept["indexes"], limits.indexes)
                self.assertLessEqual(kept["index_bytes"], limits.index_bytes)
                self.assertLessEqual(kept["ranking_bytes"], limits.ranking_bytes)

    def test_ranking_alone(self) -> None:
        """Order, scores and the reason for each hit, also for one passage and for none."""
        corpus = Desk(World(60, 5), "r1").corpus
        draw, keys = random.Random(9), sorted(corpus.chunks)
        for number in range(120):
            allowed = draw.sample(keys, draw.choice([0, 1, 7, len(keys) // 2, len(keys)]))
            if number % 5 == 0 and len(allowed) > 1:
                corpus.link(*draw.sample(allowed, 2))
            text = draw.choice([" ".join(draw.sample(EVERYDAY, 3)), "Where is " + corpus.chunks[draw.choice(keys)].name + "?"])
            postings = Postings()
            for key in allowed:
                postings.add(corpus.chunks[key], counted(corpus, key))
            limit = draw.choice([1, 5, 50])
            old, stats, terms = oracle.rank(corpus, allowed, text, limit=limit)
            new = Indexed(postings, terms, weigh)
            self.assertEqual(old, rank(corpus, allowed, text, limit=limit)[0])
            self.assertEqual(old, select(corpus, new, postings.slots, text, limit=limit))
            self.assertEqual([oracle.coverage(stats, row[0], terms) for row in old],
                             [coverage(new, row[0], terms) for row in old])


class ForgetTest(ContractTest):
    def setUp(self) -> None:
        self.desk = Desk(World(60), "r1")
        self.pins = {name: source.commit for name, source in self.desk.sources.items()}

    def ask(self, text: str, access: Grants | None = None) -> list[dict[str, object]]:
        pack = self.desk.service.retrieve(access or self.desk.access, Query(text, self.pins), NOW)
        return list(pack["payload"]["passages"])

    def words(self) -> set[str]:
        return {
            term
            for reader in self.desk.service._partitions
            if (held := self.desk.service._partitions.get(reader)) and held.postings
            for term in held.postings.terms
        }

    def test_nothing_unreadable_is_indexed(self) -> None:
        self.ask("clip the early share")
        self.assertIn("clip", self.words())
        self.assertNotIn(CANARY, " ".join(self.words()))
        everyone = Grants(self.desk.identity.values())
        everyone.principal = "worker:owner"
        self.assertTrue(self.ask(f"Where is {CANARY}_budget defined?", everyone))
        self.assertIn(CANARY, self.words())
        # The other reader's index and answers do not change by it.
        mine = self.desk.service._partitions.get(("worker:reader", "internal_research", "organization", (CORE, OS)))
        assert mine is not None and mine.postings is not None
        self.assertNotIn(CANARY, mine.postings.terms)
        self.assertEqual(self.ask(f"Where is {CANARY}_budget defined?"), [])

    def test_withdrawal_removes_the_words(self) -> None:
        everyone = Grants(self.desk.identity.values())
        everyone.engine = self.desk.access.engine
        everyone.principal = "worker:owner"
        self.ask(f"Where is {CANARY}_budget defined?", everyone)
        self.ask("clip the early share")
        everyone.withdraw(self.desk.identity[CORE, "src/secret.rs"])
        self.ask("clip the early share")  # Another reader asks. The words still go.
        self.assertNotIn(CANARY, self.words())
        self.assertEqual(len(self.desk.service._cache), 1)

    def test_losing_everything_empties_the_index(self) -> None:
        self.ask("clip the early share")
        for identity in sorted(self.desk.access.allowed):
            self.desk.access.withdraw(identity)
        self.assertEqual(self.ask("clip the early share"), [])
        self.assertEqual((len(self.desk.service._partitions), len(self.desk.service._cache)), (0, 0))

    def test_an_old_revision_leaves_no_index_behind(self) -> None:
        """The question is refused before the index is brought up to date, so it must not stay."""
        self.ask("clip the early share")
        self.desk.access.withdraw(self.desk.identity[CORE, "src/part0.rs"])
        self.pins[CORE] = "0" * 40
        self.assertEqual(self.ask("clip the early share"), [])
        self.assertEqual(len(self.desk.service._partitions), 0)

    def test_dropped_passages_leave_at_once(self) -> None:
        rule = next(key for key, chunk in self.desk.corpus.chunks.items() if chunk.path == "specs/rule1.md")
        word = self.desk.corpus.chunks[rule].text.split("Every ")[1].split()[0]
        self.assertTrue(self.ask(f"What must every {word} stay below?"))
        self.assertIn(word, self.words())
        self.desk.corpus.drop([rule])
        self.assertNotIn(word, self.words())  # Nobody had to ask again.
        self.assertEqual(len(self.desk.service._cache), 0)
        self.assertIsNone(self.desk.corpus.words.get(rule))
        self.assertNotIn(word, canonical(self.ask(f"What must every {word} stay below?")).decode())

    def test_dropped_while_a_question_is_answered(self) -> None:
        """The question starts over and never quotes what is gone."""
        rules = [key for key, chunk in self.desk.corpus.chunks.items() if chunk.path.startswith("specs/rule")]
        for number, boundary in enumerate(("before_search", "after_ranking", "before_context")):
            word = self.desk.corpus.chunks[rules[number]].text.split("Every ")[1].split()[0]

            def watch(name: str, wanted: str = boundary, rule: str = rules[number]) -> None:
                if name == wanted:
                    self.desk.corpus.drop([rule])

            self.desk.service.watch = watch
            self.assertNotIn(word, canonical(self.ask(f"What must every {word} stay below?")).decode())

    def test_only_the_changed_project_is_searched_again(self) -> None:
        core, system = {CORE: self.pins[CORE]}, {OS: self.pins[OS]}
        for scope in (core, system):
            self.desk.service.retrieve(self.desk.access, Query("kernel copy share", scope), NOW)
        before = {reader[-1]: self.desk.service._partitions.get(reader) for reader in self.desk.service._partitions}
        chunk = next(chunk for chunk in self.desk.corpus.chunks.values() if chunk.path == "src/part0.rs")
        self.desk.corpus.put(replace(chunk, id="extra", text="harbour crane"))
        for scope in (core, system):
            self.desk.service.retrieve(self.desk.access, Query("kernel copy share", scope), NOW)
        after = {reader[-1]: self.desk.service._partitions.get(reader) for reader in self.desk.service._partitions}
        self.assertIs(before[(OS,)], after[(OS,)])
        self.assertIsNot(before[(CORE,)], after[(CORE,)])
        found = after[(CORE,)]
        assert found is not None and found.postings is not None
        self.assertIn("harbour", found.postings.terms)

    def test_the_same_question_again(self) -> None:
        """A kept ranking is used only while what is in reach, the limit and the way of searching are the same."""
        text, service = "clip the early share", self.desk.service
        first = self.ask(text)
        self.assertEqual((self.ask(text), len(service._cache)), (first, 1))
        chunk = next(chunk for chunk in self.desk.corpus.chunks.values() if chunk.path == "src/part0.rs")
        self.desk.corpus.put(replace(chunk, id="added", evidence_class="claim", text=text))
        self.assertEqual((self.ask(text)[0]["text"], len(service._cache)), (text, 1))
        # A decision can end by the clock alone. That changes the sources and not the policy epoch.
        self.desk.access.allowed.discard(chunk.identity)
        self.assertNotIn(chunk.identity, {row["source"] for row in self.ask(text)})
        self.desk.access.allowed.add(chunk.identity)
        self.assertEqual(self.ask(text)[0]["text"], text)

    def test_a_new_link_is_followed(self) -> None:
        text = "What must every number stay below?"
        rows = self.ask(text)
        quiet = next(chunk for chunk in self.desk.corpus.chunks.values() if chunk.path == "docs/a1.md")
        self.assertNotIn(quiet.identity, {row["source"] for row in rows})
        first = next(key for key, chunk in self.desk.corpus.chunks.items() if chunk.identity == rows[0]["source"])
        self.desk.corpus.link(first, quiet.id)
        found = {row["source"]: row["found_by"] for row in self.ask(text)}
        self.assertEqual(found.get(quiet.identity), "graph")

    def test_a_claim_ends_while_a_question_is_answered(self) -> None:
        """A withdrawal elsewhere raises the policy epoch, and with it ends the claim's recorded status."""
        chunk = next(chunk for chunk in self.desk.corpus.chunks.values() if chunk.path == "src/part0.rs")
        claim = replace(chunk, id="claim", evidence_class="claim", text="The harbour crane holds nine tons.")
        for boundary in ("before_search", "after_ranking", "before_context"):
            self.desk.corpus.drop(["claim"])
            self.desk.corpus.put(replace(claim, policy_epoch=self.desk.access.epoch))
            self.desk.service.watch = lambda name: None
            self.assertTrue(self.ask("harbour crane tons"))

            def watch(name: str, wanted: str = boundary) -> None:
                if name == wanted:
                    self.desk.access.withdraw("source:other")

            self.desk.service.watch = watch
            self.assertEqual(self.ask("harbour crane tons"), [], boundary)

    def test_limit_and_way_have_their_own_ranking(self) -> None:
        name = next(chunk.name for chunk in self.desk.corpus.chunks.values() if chunk.path == "src/part0.rs" and "_" in chunk.name)
        text, found = f"Where is {name} used early?", []
        for limit, lexical_only in ((1, False), (5, False), (5, True), (1, False)):
            query = Query(text, self.pins, limit=limit, lexical_only=lexical_only)
            rows = self.desk.service.retrieve(self.desk.access, query, NOW)["payload"]["passages"]
            found.append((len(rows), {row["found_by"] for row in rows}))
        self.assertEqual([count for count, _ in found], [1, 5, 5, 1])
        self.assertIn("symbol", found[1][1])
        self.assertEqual(found[2][1], {"lexical"})
        self.assertEqual(len(self.desk.service._cache), 3)

    def test_a_new_commit_replaces_the_old_one(self) -> None:
        """The same names with other text: no word, count or ranking of the old commit is used."""
        world = World(60)
        moving, fresh = Desk(world, "r1"), Desk(world, "r2")
        texts = [question.text for question in world.questions] + ["clip the early share"]
        for text in texts:
            moving.ask(text)
        source = moving.sources[CORE] = fresh.sources[CORE]
        moving.corpus.forget(CORE)
        self.assertEqual({chunk.repository for chunk in moving.corpus.chunks.values()}, {OS})
        moving.corpus.add(build_index(source), source.blob, lambda path: fresh.identity.get((CORE, path)))
        moving.service.refs.observe(CORE, "main", source.commit, set())
        moving.access.allowed = fresh.access.allowed
        for text in texts:
            self.assertEqual(moving.ask(text)["payload"], fresh.ask(text)["payload"])

    def test_a_dead_service_is_not_kept(self) -> None:
        for _ in range(5):
            Service(self.desk.corpus, self.desk.service.refs, ACTOR)
        self.desk.corpus.drop([])
        self.assertEqual(len(self.desk.corpus._watchers), 1)

    def test_no_question_text_is_kept(self) -> None:
        self.ask("Who repaired the harbour crane?")
        self.assertNotIn("harbour", repr(self.desk.service._cache._held))
        self.assertIn(sha256(b"Who repaired the harbour crane?"), repr(self.desk.service._cache._held))


class LimitTest(ContractTest):
    def test_a_partial_over_budget_index_never_scores(self) -> None:
        pair = Pair(235, Limits(index_bytes=3500))
        pins = {name: source.commit for name, source in pair.desks[0].sources.items()}
        pair.compare(self, Query(pair.world.questions[0].text, pins), 0, None)
        service = pair.desks[1].service
        self.assertLessEqual(service.kept()["index_bytes"], 3500)
        self.assertEqual(service.kept()["indexes"], 1)
        self.assertTrue(all(service._partitions.get(key).postings is None for key in service._partitions))

    def test_ten_thousand_different_questions(self) -> None:
        corpus = Corpus()
        where = {"id": "example.invalid/synthetic/core", "commit": "a" * 40, "tree": "b" * 40}
        for number in range(12):
            corpus.commits[where["id"]] = where["commit"]
            corpus.put(Chunk(f"key-{number}", f"source:git_blob:{number:064x}", where["id"], where["commit"], where["tree"],
                             f"src/{number}.rs", "c" * 40, (1, MAX_LINES), "", f"one::name_{number}", "IMPLEMENTED", (),
                             f"word{number} common text"))
        limits = Limits(rankings=300, ranking_bytes=100_000, packs=200)
        service = Service(corpus, RefTracker(), ACTOR, limits=limits)
        access = Grants(chunk.identity for chunk in corpus.chunks.values())
        pins = {where["id"]: where["commit"]}
        allowed = access.permitted("retrieval", access.allowed, NOW)
        reader = access.principal, access.purpose, access.audience, (where["id"],)
        most = 0
        for number in range(10_000):
            service._search(access, Query(f"common word{number % 12} q{number}", pins), reader, allowed, frozenset(),
                            lambda *given: {}, NOW)
            most = max(most, service._cache.used)
        kept = service.kept()
        self.assertLessEqual(most, limits.ranking_bytes)
        self.assertLessEqual(kept["rankings"], limits.rankings)
        self.assertEqual(kept["rankings"] + kept["rankings_evicted"], 10_000)
        self.assertEqual(kept["indexes"], 1)

    def test_old_packs_can_no_longer_be_exported(self) -> None:
        desk = Desk(World(20), "r1")
        desk.service = Service(desk.corpus, desk.service.refs, ACTOR, limits=Limits(packs=2, traces=2))
        packs = [desk.ask(f"What must every rule{number} stay below?") for number in range(4)]
        self.assertEqual([row["envelope"]["subject"]["id"] for row in packs],
                         [f"context:pack:{number}" for number in range(1, 5)])
        self.assertEqual([row["envelope"]["subject"]["id"] for row in desk.service.traces],
                         ["context:trace:3", "context:trace:4"])
        self.assertEqual(desk.service.kept()["packs"], 2)
        with self.assertRaises(ContractError) as caught:
            desk.service.export(desk.access, packs[0], "local_model", NOW)
        self.assertEqual(caught.exception.code, "unknown_pack")
        desk.service.export(desk.access, packs[2], "local_model", NOW)


if __name__ == "__main__":
    unittest.main()
