"""Host-authored relevance signals for exact, permitted citations."""

from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field

from fzkml_common import ContractError
from retrieval import Chunk
from retrieval.rank import matches, names

AUTHORITY = ("reviewed", "recorded", "unreviewed")


@dataclass(frozen=True)
class Pin:
    source: str
    repository: str
    commit: str
    tree: str
    blob: str
    path: str
    span: tuple[int, int]
    symbol: str

    @classmethod
    def of(cls, chunk: Chunk) -> "Pin":
        return cls(chunk.identity, chunk.repository, chunk.commit, chunk.tree, chunk.blob,
                   chunk.path, chunk.span, chunk.symbol)


@dataclass(frozen=True)
class Hints:
    """The operator registers these from reviewed records. Neither a provider nor passage text supplies them."""

    authority: Mapping[Pin, str] = field(default_factory=dict)
    counterevidence: tuple[tuple[Pin, Pin], ...] = ()

    def __post_init__(self) -> None:
        if set(self.authority.values()) - set(AUTHORITY) or any(one == other for one, other in self.counterevidence):
            raise ContractError("invalid_evidence_hint")

    def order(
        self, question: str, ranked: Sequence[str], chunks: Mapping[str, Chunk], permitted: Set[str],
    ) -> tuple[list[str], list[tuple[str, str]]]:
        """Prefer exact code names and trusted authority. Return only pinned, exportable counterevidence."""
        asked = set(names(question))
        exact = {key for key in ranked if key in permitted and any(
            name == chunks[key].symbol or matches(chunks[key], name) for name in asked
        )}

        def priority(key: str) -> tuple[bool, int]:
            authority = self.authority.get(Pin.of(chunks[key]), "recorded") if key in permitted else "unreviewed"
            return key not in exact, AUTHORITY.index(authority)

        ordered = sorted(ranked, key=priority)
        claims = {Pin.of(chunks[key]): key for key in ordered[:3] if key in permitted}
        known = {Pin.of(chunks[key]): key for key in sorted(permitted)} if self.counterevidence else {}
        pairs = []
        for left, right in self.counterevidence:
            for anchor, contrary in ((left, right), (right, left)):
                if anchor in claims and contrary in known and (known[contrary], claims[anchor]) not in pairs:
                    pairs.append((claims[anchor], known[contrary]))
        return ordered, pairs
