"""Stand-ins for models, so that the whole path runs without one. They have learned nothing.

The embedder counts words and puts words of the same meaning together with a list that a person wrote. How
well it searches says how good that list is and nothing about any real model.
"""

import hashlib
from collections.abc import Sequence
from math import isqrt

from fzkml_common import canonical, sha256
from retrieval.rank import tokens

from .provider import LARGEST, Answer, Model

_ALIKE = """
prove proof prover proving convince
verify verifier verification check checker validate
hide hidden conceal secret private confidential
share split shard fragment piece
aggregate aggregation combine merge sum total
aggregator server coordinator
device client participant phone
dropout drop vanish disappear leave
train training learn learning fit
round epoch iteration
update gradient delta
clip clipping cap truncate
limit bound maximum most below ceiling
budget allowance spend spending
noise random randomness perturb
overflow wrap exceed
error failure fail fault
return give yield
refuse reject deny decline
memory page frame ram
schedule scheduler scheduling
boot start startup launch
driver peripheral
interrupt irq signal
kernel supervisor
process task thread
permission right capability authorization
key credential
rotate rotation renew replace
theorem lemma statement
invariant property
specification requirement rule
model checker exploration
unsafe raw unchecked
compile build compiler
small tiny compact short
fast quick speed latency
reuse repeat again twice
erase delete wipe zero clear
""".strip()
MEANING = {word: line.split()[0] for line in reversed(_ALIKE.split("\n")) for word in line.split()}


def _digest(name: str, content: object) -> str:
    return sha256(canonical({"synthetic": name, "content": content}))


class WordEmbedder:
    """Every word adds to a few places of the vector. Deterministic on every platform."""

    def __init__(self, dimensions: int = 256) -> None:
        self.model = Model(
            name="synthetic/words", role="embedding", build=_digest("words", MEANING), tokenizer=_digest("tokens", 1),
            dimensions=dimensions, pooling="mean", query_prefix="query: ", passage_prefix="passage: ",
            normalization="l2",
        )
        self.texts = 0
        """How many were embedded. Tests use it to see what was asked for."""

    def embed(self, texts: Sequence[str]) -> Answer:
        self.texts += len(texts)
        return Answer(self.model.digest, [self._one(text) for text in texts])

    def _one(self, text: str) -> list[int]:
        total = [0] * self.model.dimensions
        words = set(tokens(text.split(": ", 1)[-1])) or {"nothing"}
        for word in words:
            seed = hashlib.sha256(MEANING.get(word, word).encode()).digest()
            for at in range(4):
                place = int.from_bytes(seed[4 * at : 4 * at + 4]) % len(total)
                total[place] += 1 if seed[16 + at] & 1 else -1
        if not any(total):
            total[0] = 1
        square = sum(part * part for part in total)
        # Rounded to nearest with whole numbers only.
        length = isqrt(square << 32)
        return [(2 * LARGEST * (part << 16) + length) // (2 * length) for part in total]


class OverlapReranker:
    """Scores by how much of the question a passage holds, and by words that stand side by side in both."""

    def __init__(self) -> None:
        self.model = Model(
            name="synthetic/overlap", role="reranking", build=_digest("overlap", MEANING),
            tokenizer=_digest("tokens", 1), dimensions=0,
        )

    def score(self, question: str, passages: Sequence[str]) -> Answer:
        asked = self._words(question)
        pairs = set(zip(asked, asked[1:], strict=False))
        rows = []
        for passage in passages:
            words = self._words(passage)
            shared = len(set(asked) & set(words))
            rows.append(1000 * shared // max(1, len(set(asked))) + 200 * len(pairs & set(zip(words, words[1:], strict=False))))
        return Answer(self.model.digest, rows)

    @staticmethod
    def _words(text: str) -> list[str]:
        return [MEANING.get(word, word) for word in tokens(text)]
