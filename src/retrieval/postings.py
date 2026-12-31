"""An inverted index over the passages one caller may read, and nothing else.

It holds the same numbers as ``rank.Statistics``, by term instead of by passage. Adding and removing
passages one at a time gives the same index as building it again.
"""

import re
from array import array
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping

from .corpus import Chunk
from .rank import NONE

Weigh = Callable[[int, int], int]
"""Weight of a term from the number of passages and how many contain it."""
_COUNT = (1 << 32) - 1
# Rough sizes in CPython, for the cache limit. The README compares them with real memory.
_PER_TERM, _PER_PASSAGE, _PER_POSTING = 260, 330, 9


class Postings:
    def __init__(self) -> None:
        self.keys: list[str] = []
        """Passage by slot. A slot is never used twice, so every list below stays in order."""
        self.slots: dict[str, int] = {}
        self.lengths = array("I")
        self.terms: dict[str, array[int]] = {}
        """For each term, slot and count in one number."""
        self.named: dict[str, set[str]] = {}
        """Passages by the last part of their name."""
        self.words = 0
        self.entries = 0

    def __len__(self) -> int:
        return len(self.slots)

    @property
    def size(self) -> int:
        """Estimated bytes."""
        return _PER_TERM * len(self.terms) + _PER_PASSAGE * len(self.keys) + _PER_POSTING * self.entries

    @property
    def worn(self) -> bool:
        """More than half of the slots are empty, so building again is better."""
        return len(self.keys) > 2 * len(self.slots) + 16

    def add(self, chunk: Chunk, words: Mapping[str, int]) -> None:
        slot = len(self.keys)
        self.keys.append(chunk.id)
        self.slots[chunk.id] = slot
        length = sum(words.values())
        self.lengths.append(length)
        self.words += length
        self.entries += len(words)
        for term, count in words.items():
            found = self.terms.get(term)
            if found is None:
                found = self.terms[term] = array("Q")
            found.append(slot << 32 | count)
        self.named.setdefault(last_part(chunk.name), set()).add(chunk.id)

    def add_within(self, chunk: Chunk, words: Mapping[str, int], available: int) -> bool:
        """Leave the index alone when adding a passage would exceed its estimated budget."""
        extra = _PER_PASSAGE + _PER_POSTING * len(words) + _PER_TERM * sum(term not in self.terms for term in words)
        if self.size + extra > available:
            return False
        self.add(chunk, words)
        return True

    def remove(self, chunk: Chunk, words: Mapping[str, int]) -> None:
        slot = self.slots.pop(chunk.id)
        self.keys[slot] = ""
        self.words -= self.lengths[slot]
        self.lengths[slot] = 0
        self.entries -= len(words)
        for term in words:
            found = self.terms[term]
            if len(found) == 1:
                del self.terms[term]
            else:
                del found[bisect_left(found, slot << 32)]
        name = last_part(chunk.name)
        self.named[name].discard(chunk.id)
        if not self.named[name]:
            del self.named[name]

    def count(self, term: str, key: str, others: Mapping[str, "array[int]"]) -> int:
        found, slot = others.get(term) or self.terms.get(term), self.slots.get(key)
        if found is None or slot is None:
            return 0
        at = bisect_left(found, slot << 32)
        return found[at] & _COUNT if at < len(found) and found[at] >> 32 == slot else 0

    def seen(self, term: str) -> int:
        return len(self.terms.get(term, ()))

    def joined(self, terms: Iterable[str], slots: Collection[int]) -> "array[int]":
        """Postings, in these slots, of one word that stands for all of these. Counts of one passage are added."""
        counts = Counter[int]()
        for term in terms:
            for entry in self.terms.get(term, ()):
                if entry >> 32 in slots:
                    counts[entry >> 32] += entry & _COUNT
        return array("Q", [slot << 32 | count for slot, count in sorted(counts.items())])

    def scores(self, weights: Mapping[str, int], others: Mapping[str, "array[int]"]) -> dict[str, int]:
        """The sum that ``Statistics.score`` gives, for every passage that has one of the terms.

        ``others`` holds postings of terms that are in no passage themselves.
        """
        average = max(1, self.words // max(1, len(self.slots)))
        lengths, totals = self.lengths, dict[int, int]()
        for term, weight in weights.items():
            # Many passages share count and length, and then the value is the same.
            known: dict[tuple[int, int], int] = {}
            for entry in others[term] if term in others else self.terms.get(term, ()):
                slot, count = entry >> 32, entry & _COUNT
                pair = count, lengths[slot]
                value = known.get(pair)
                if value is None:
                    norm = 300 + 900 * pair[1] // average
                    value = known[pair] = weight * (2200 * count) // (1000 * count + norm)
                totals[slot] = totals.get(slot, 0) + value
        keys = self.keys
        return {keys[slot]: total for slot, total in totals.items()}


def last_part(name: str) -> str:
    """Two names can only match if this is equal: see ``rank.matches``."""
    return re.split(r"::|\.", name)[-1]


class Indexed:
    """What the ranking needs to know, read from postings. Same answers as ``rank.Statistics``."""

    def __init__(
        self, postings: Postings, terms: Collection[str], weigh: Weigh, alike: Mapping[str, Collection[str]] = NONE,
    ) -> None:
        self.postings = postings
        self.total = len(postings)
        missing = {term for term in set(terms) & alike.keys() if not postings.seen(term)}
        own = {entry >> 32 for term in set(terms) for entry in postings.terms.get(term, ())} if missing else set()
        self.others = {term: found for term in missing if (found := postings.joined(alike[term], own))}
        self.weights = {
            term: weigh(self.total, len(self.others.get(term, ())) or postings.seen(term)) for term in sorted(set(terms))
        }

    def weight(self, term: str) -> int:
        return self.weights[term]

    def scores(self) -> dict[str, int]:
        return self.postings.scores(self.weights, self.others)

    def present(self, key: str) -> list[str]:
        return [term for term in self.weights if self.postings.count(term, key, self.others)]

    def candidates(self, name: str) -> Iterable[str]:
        return self.postings.named.get(last_part(name), ())
