"""Passages of pinned files, each with a full citation, evidence class and limitations."""

import json
import re
import weakref
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record
from repo_index import Index
from repo_index.text import split_lines
from source_identity import git_object_id

from .bounded import Bounded

MAX_LINES = 120
WORD_BYTES = 64 << 20
"""Room for word counts of single passages. They are only needed to build or change postings."""
_LIMITS = {
    "implementation": "Shows what the code says, not that it runs or is correct.",
    "test": "Shows what is checked, not that it passed.",
    "specification": "States what is intended, not that anything meets it.",
    "decision": "Records a decision. Later ones may replace it.",
    "documentation": "Prose. It may lag behind the code.",
    "configuration": "Shows settings, not the outcome of a run.",
    "claim": "A claim, with the review state recorded in the claim graph.",
}
_CLASS = {
    "adr": "decision",
    "specification": "specification",
    "document": "documentation",
    "json-schema": "specification",
    "json-document": "configuration",
    "workflow": "configuration",
    "workflow-job": "configuration",
    "cargo-package": "configuration",
    "cargo-feature": "configuration",
}
_CODE = {
    "fn",
    "function",
    "method",
    "struct",
    "enum",
    "trait",
    "class",
    "const",
    "static",
    "type",
    "macro",
    "impl",
    "py-binding-fn",
    "py-binding-class",
    "py-binding-module",
    "py-binding-value",
}


_STATUS = re.compile(r"[*_>#\s]*status\b[*_\s]*[:,][*_\s]*(\S.*)", re.IGNORECASE)


def own_status(lines: list[str]) -> str | None:
    """What a document says about its own standing near its top, such as ``Status: proposed``.

    Quoted, not interpreted. Without it, a later section of a draft reads like a decision.
    """
    for line in lines[:20]:
        found = _STATUS.fullmatch(line)
        if found:
            text = "".join(c if c.isprintable() else " " for c in found[1])
            return f"The document gives its own status as: {text.replace('*', '').strip()[:200]}"
    return None


@dataclass(frozen=True)
class Chunk:
    id: str
    identity: str
    """Source identity from #8. Rights attach to this."""
    repository: str
    commit: str
    tree: str
    path: str
    blob: str
    span: tuple[int, int]
    symbol: str
    name: str
    """Its own name only. An alias can come from a file the reader may not see."""
    evidence_class: str
    limitations: tuple[str, ...]
    text: str
    expires_at: str | None = None
    policy_epoch: int | None = None
    """For a claim: until when, and under which epoch, its recorded status holds."""

    def standing(self, now: str, epoch: int) -> bool:
        """A status that ran out, or that predates a withdrawal, must not be shown."""
        return (self.expires_at is None or now < self.expires_at) and (
            self.policy_epoch in (None, epoch)
        )

    def citation(self) -> dict[str, Any]:
        return {
            "repository": self.repository,
            "commit": self.commit,
            "tree": self.tree,
            "path": self.path,
            "blob": self.blob,
            "span": list(self.span),
            "symbol": self.symbol,
        }


class Corpus:
    """Chunks of one or more indexed commits. One commit per repository."""

    def __init__(self, word_bytes: int = WORD_BYTES) -> None:
        self.chunks: dict[str, Chunk] = {}
        self.links: dict[str, set[str]] = {}
        """Undirected neighbours from resolved index edges."""
        self.commits: dict[str, str] = {}
        self.words: Bounded[str, Counter[str]] = Bounded(1 << 62, word_bytes)
        """Word counts by chunk, filled by the ranker and dropped with the chunk."""
        self.epoch = 0
        """Bumped by every change."""
        self.changes: Counter[str] = Counter()
        """Additions and links by repository, so one leaves caches about others alone. Who must know of a
        removal is told, see ``tell``."""
        self.sources: dict[str, dict[str, set[str]]] = {}
        """Chunks by repository and source identity. Rights are asked by identity."""
        self.timed: set[str] = set()
        """Chunks whose standing can end by itself."""
        self._watchers: list[weakref.WeakMethod[Callable[[Collection[str]], None]]] = []

    def add(
        self,
        index: Index,
        read: Callable[[str], bytes],
        identity: Callable[[str], str | None],
        paths: Callable[[str], bool] = lambda path: True,
    ) -> None:
        """Add one index. ``read`` maps a blob id to bytes, ``identity`` a path to its source.

        A file without a registered identity is left out: nothing could permit its use.
        """
        where = index.document["repository"]
        if where["id"] in self.commits:
            raise ContractError("repository_already_added")
        self.commits[where["id"]] = where["commit"]
        texts: dict[str, list[str]] = {}
        # Sections cover a document from its first heading, so its whole text would only repeat.
        divided = {item["path"] for item in index.symbols.values() if item["kind"] == "section"}
        first_part: dict[str, str] = {}
        for key, symbol in index.symbols.items():
            kind = symbol["kind"]
            if (kind not in _CODE and kind not in _CLASS and kind != "section") or (
                symbol["span"] is None or not paths(symbol["path"])
            ):
                continue
            if "#doc:" in key and symbol["path"] in divided:
                continue
            source = identity(symbol["path"])
            if source is None:
                continue
            blob = symbol["blob"]
            if blob not in texts:
                content = read(blob)
                if git_object_id("blob", content) != blob:
                    raise ContractError("content_mismatch")
                texts[blob] = split_lines(content.decode("utf-8", "replace"))
            first, last = symbol["span"]
            stop = min(last, first + MAX_LINES - 1, len(texts[blob]))
            text = "\n".join(texts[blob][first - 1 : stop])
            if not text.strip():
                continue
            found = self._class(index, symbol)
            limits = [_LIMITS[found]]
            status = own_status(texts[blob]) if kind in ("section", "document", "adr") else None
            if status:
                limits.append(status)
            if stop < last:
                limits.append("Shortened to the first lines of a longer passage.")
            if symbol["active"] != "active":
                limits.append(f"Conditional code: {symbol['active']} under this build selection.")
            self.put(
                Chunk(
                    id=key,
                    identity=source,
                    repository=where["id"],
                    commit=where["commit"],
                    tree=where["tree"],
                    path=symbol["path"],
                    blob=blob,
                    span=(first, stop),
                    symbol=key,
                    name=symbol["name"],
                    evidence_class=found,
                    limitations=tuple(limits),
                    text=text,
                )
            )
            if kind == "section":  # References to the document lead to its opening section.
                document = f"{where['id']}#doc:{symbol['path']}"
                held = first_part.get(document)
                if held is None or first < self.chunks[held].span[0]:
                    first_part[document] = key
        for edge in index.document["edges"]:
            ends = [first_part.get(edge[end], edge[end]) for end in ("source", "target")]
            if (
                edge["confidence"] == "resolved"
                and set(ends) <= self.chunks.keys()
                and (ends[0] != ends[1])
            ):
                self.link(*ends)

    @staticmethod
    def _class(index: Index, symbol: dict[str, Any]) -> str:
        if symbol["test"]:
            return "test"
        kind = symbol["kind"]
        if kind == "section":  # A section is as strong as the document around it.
            parent = index.symbols.get(f"{symbol['repo']}#doc:{symbol['path']}")
            kind = parent["kind"] if parent else "document"
        return _CLASS.get(kind, "implementation")

    def put(self, chunk: Chunk) -> None:
        if chunk.id in self.chunks:
            raise ContractError("duplicate_chunk")
        self.chunks[chunk.id] = chunk
        self.sources.setdefault(chunk.repository, {}).setdefault(chunk.identity, set()).add(chunk.id)
        if chunk.expires_at is not None or chunk.policy_epoch is not None:
            self.timed.add(chunk.id)
        self._changed({chunk.repository})

    def link(self, left: str, right: str) -> None:
        self.links.setdefault(left, set()).add(right)
        self.links.setdefault(right, set()).add(left)
        self._changed({self.chunks[key].repository for key in (left, right) if key in self.chunks})

    def _changed(self, repositories: Iterable[str]) -> None:
        self.epoch += 1
        self.changes.update(repositories)

    def tell(self, forget: Callable[[Collection[str]], None]) -> None:
        """Call this bound method with the keys of chunks that are about to go."""
        self._watchers.append(weakref.WeakMethod(forget))

    def forget(self, repository: str) -> None:
        """Drop everything of one repository, so that ``add`` can bring it in at another commit."""
        self.drop([key for keys in self.sources.get(repository, {}).values() for key in keys])
        self.commits.pop(repository, None)

    def drop(self, keys: Iterable[str]) -> None:
        """Remove chunks, for example ``repo_index.stale_keys(changes)`` after a refresh."""
        going = {key for key in keys if key in self.chunks}
        self._watchers = [item for item in self._watchers if item() is not None]
        for watcher in self._watchers:
            forget = watcher()
            if forget is not None:
                forget(going)
        for key in going:
            chunk = self.chunks.pop(key)
            self.words.pop(key)
            self.timed.discard(key)
            held = self.sources[chunk.repository]
            held[chunk.identity].discard(key)
            if not held[chunk.identity]:
                del held[chunk.identity]
            for other in self.links.pop(key, set()):
                self.links.get(other, set()).discard(key)
        self.epoch += 1


def claim_chunks(
    registry: bytes,
    path: str,
    where: dict[str, str],
    identity: str,
    decisions: dict[str, Record],
) -> list[Chunk]:
    """One chunk per claim in a Core-style registry, labelled with its claim graph decision.

    A claim without a decision is left out rather than shown without its status.
    """
    lines = split_lines(registry.decode())
    chunks = []
    for claim in json.loads(registry)["claims"]:
        record = decisions.get(claim["id"])
        if record is None:
            continue
        if record["envelope"]["kind"] != "claim.decision" or (
            record["payload"]["claim"] != claim["id"]
        ):
            raise ContractError("wrong_decision")
        mark = f'"id": "{claim["id"]}"'
        at = next((n for n, line in enumerate(lines, 1) if mark in line), None)
        if at is None:
            raise ContractError("claim_not_located")
        size = json.dumps(claim, indent=2).count("\n")
        stop = min(at + size - 2, len(lines))
        body = record["payload"]
        shown = [name for name in ("stated", "observed", "reproduced", "supported") if body[name]]
        outcome = record["envelope"]["decision"]["outcome"]
        why = ", ".join(record["envelope"]["decision"]["reasons"])
        chunks.append(
            Chunk(
                id=f"{where['id']}#claim:{claim['id']}",
                identity=identity,
                repository=where["id"],
                commit=where["commit"],
                tree=where["tree"],
                path=path,
                blob=git_object_id("blob", registry),
                span=(at, stop),
                symbol=claim["id"],
                name=claim["id"],
                evidence_class="claim",
                limitations=(
                    f"Claim graph: {outcome} ({why}). Shown: {', '.join(shown) or 'nothing'}.",
                    *body["limitations"],
                ),
                text=claim["statement"],
                expires_at=body["expires_at"],
                policy_epoch=record["envelope"]["policy_epoch"],
            )
        )
    return chunks
