"""Build, refresh, compare and query revision-bound indexes."""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

from fzkml_common import ContractError, canonical, sha256

from . import facts as facts_module
from .link import NAME_ONLY, Linker, digest
from .rust import Declaration
from .source import Source

VERSION = "1.1.0"
MANIFEST_VERSION = "1.0.0"
# Containment is structural: a changed function does not change its siblings.
_STRUCTURAL = {"contains"}
_NAME_SEPARATORS = re.compile(r"(?=(::|\.))")


def selection(
    features: dict[str, list[str]] | None = None, cfg: dict[str, bool | str] | None = None
) -> dict:
    """Declared build selection. Undeclared cfg flags stay unknown."""
    return {
        "features": [
            {"package": k, "features": sorted(set(v))} for k, v in sorted((features or {}).items())
        ],
        "cfg": [{"flag": k, "value": v} for k, v in sorted((cfg or {}).items())],
    }


class FactCache:
    """Facts by (extractor, path, blob). Only content-addressed keys are stored."""

    def __init__(self):
        self._rows: dict[tuple[str, str], dict] = {}
        self.extracted: list[str] = []
        self.linked = 0

    def flush(self) -> None:
        """All facts of one build have been read. `cache.PersistentCache` stores them now."""

    def get(self, source: Source, entry) -> dict:
        key = (entry.path, entry.oid)
        if key not in self._rows:
            self._rows[key] = facts_module.extract(entry.path, source.blob(entry.oid))
            self.extracted.append(entry.path)
        return self._rows[key]

    def keep(self, entries) -> None:
        live = {(e.path, e.oid) for e in entries}
        self._rows = {k: v for k, v in self._rows.items() if k in live}


@dataclass(frozen=True)
class Outward:
    """What a repository takes from outside, in words. The document keeps only digests of it."""

    names: dict[str, frozenset[str]] = field(default_factory=dict)  # symbol key -> full paths
    crates: dict[tuple[str, str], list[dict]] = field(default_factory=dict)  # (package, alias)
    libraries: dict[str, str] = field(default_factory=dict)  # package -> library name
    rust: dict[str, Declaration] = field(default_factory=dict)


@dataclass
class Index:
    document: dict
    outward: Outward = field(default_factory=Outward, repr=False, compare=False)
    symbols: dict[str, dict] = field(init=False, repr=False)

    def __post_init__(self):
        self.symbols = {s["key"]: s for s in self.document["symbols"]}
        self._incoming: dict[str, list[dict]] = defaultdict(list)
        self._outgoing: dict[str, list[dict]] = defaultdict(list)
        for edge in self.document["edges"]:
            self._incoming[edge["target"]].append(edge)
            self._outgoing[edge["source"]].append(edge)

    @cached_property
    def digest(self) -> str:
        """Digest of the canonical document. Two builds agree exactly when this does."""
        return sha256(canonical(self.document))

    def manifest(self) -> dict:
        """Payload for a `symbol.index` record. The document itself can exceed 1 MiB."""
        kept = (
            "extractor",
            "scope",
            "repository",
            "selection",
            "coverage",
            "skipped",
            "unresolved_paths",
            "limitations",
        )
        return {k: self.document[k] for k in kept} | {
            "schema_version": MANIFEST_VERSION,
            "document": self.digest,
            "symbols": len(self.symbols),
            "edges": len(self.document["edges"]),
            "dependencies": len(self.document["dependencies"]),
        }

    def incoming(self, key: str) -> list[dict]:
        return self._incoming.get(key, [])

    def outgoing(self, key: str) -> list[dict]:
        return self._outgoing.get(key, [])

    def find(self, name: str) -> list[dict]:
        """Exact, alias, then suffix matches. Every candidate is returned."""
        rows = self.document["symbols"]
        for test in (
            lambda s: name in (s["key"], s["name"]),
            lambda s: name in s["aliases"],
            lambda s: s["name"].endswith((f"::{name}", f".{name}")),
        ):
            if found := [s for s in rows if s["kind"] != "file" and test(s)]:
                return found
        return []

    def find_many(self, names: Iterable[str]) -> dict[str, list[dict]]:
        """Use one pass for a batch, with the same priority and ordering as ``find``."""
        requested = dict.fromkeys(names)
        if len(requested) < 2:
            return {name: self.find(name) for name in requested}
        exact, aliases, suffixes = defaultdict(list), defaultdict(list), defaultdict(list)
        for symbol in self.document["symbols"]:
            if symbol["kind"] == "file":
                continue
            name = symbol["name"]
            for matched in {symbol["key"], name} & requested.keys():
                exact[matched].append(symbol)
            for matched in set(symbol["aliases"]) & requested.keys():
                aliases[matched].append(symbol)
            endings = {name[match.end(1):] for match in _NAME_SEPARATORS.finditer(name)}
            for matched in endings & requested.keys():
                suffixes[matched].append(symbol)
        return {name: exact.get(name) or aliases.get(name) or suffixes.get(name) or [] for name in requested}

    def tests_for(self, key: str) -> list[str]:
        """Tests that reach a symbol through resolved or ambiguous references."""
        reached = dependents(self, {key}, possible=False)
        return sorted(k for k in reached if self.symbols[k]["test"])

    def asserted_in(self, key: str) -> list[str]:
        """Tests with an assertion about this very symbol. The rest of `tests_for` only reaches it."""
        return sorted({e["source"] for e in self.incoming(key) if e["kind"] == "asserts"})

    def citation(self, key: str) -> dict:
        symbol, repo = self.symbols[key], self.document["repository"]
        return {
            "repo": repo["id"],
            "commit": repo["commit"],
            "tree": repo["tree"],
            "path": symbol["path"],
            "blob": symbol["blob"],
            "span": list(symbol["span"]),
            "symbol": key,
            "index": self.digest,
            "active": symbol["active"],
        }

    def rust_context(self, key: str) -> dict | None:
        """Return source-derived Rust context for a key from a fresh build of this index."""
        if self.document["extractor"] != facts_module.EXTRACTOR:
            return None
        declaration = self.outward.rust.get(key)
        if declaration is None:
            return None
        symbol = self.symbols[key]
        target = declaration.target
        return {
            "evidence": "static",
            "definition": self.citation(key),
            "kind": symbol["kind"],
            "visibility": declaration.visibility,
            "enclosing_modules": [
                {"name": name, "visibility": visibility} for name, visibility in declaration.enclosing_modules
            ],
            "test": symbol["test"],
            "cfg": list(symbol["cfg"]),
            "target": {"crate": target.crate, "kind": target.kind, "root": target.root, "blob": target.blob,
                       "features": list(target.features), "no_std": target.no_std},
            "dependencies": [
                {"kind": edge["kind"], "confidence": edge["confidence"], "target": self.citation(edge["target"])}
                for edge in self.outgoing(key) if edge["kind"] != "contains"
            ],
        }


def build(
    source: Source, chosen: dict | None = None, cache: FactCache | None = None, scope: str = "main"
) -> Index:
    """Index one commit. `scope` separates a pull request overlay from main."""
    chosen, cache = chosen or selection(), FactCache() if cache is None else cache
    facts, skipped, coverage = {}, [], defaultdict(Counter)
    for entry in source.entries:
        if entry.kind != "blob":
            row = {"class": entry.kind, "skipped": f"{entry.kind}-not-followed", "data": None}
        else:
            row = cache.get(source, entry)
        facts[entry.path] = row
        coverage[row["class"]]["skipped" if row["skipped"] else "indexed"] += 1
        if row["skipped"]:
            skipped.append({"path": entry.path, "oid": entry.oid, "reason": row["skipped"]})
    cache.flush()
    cache.linked += 1
    linked = Linker(source.repo_id, source.entries, facts, chosen).run()
    for symbol in linked.symbols.values():
        symbol["aliases"] = sorted(set(symbol["aliases"]))
    edges = [
        dict(zip(("source", "target", "kind", "confidence"), e, strict=True))
        for e in sorted(linked.edges)
    ]
    return Index(
        {
            "schema_version": VERSION,
            "extractor": facts_module.EXTRACTOR,
            "scope": scope,
            "repository": {"id": source.repo_id, "commit": source.commit, "tree": source.tree},
            "selection": chosen,
            "symbols": [linked.symbols[k] for k in sorted(linked.symbols)],
            "edges": edges,
            "dependencies": sorted(linked.dependencies, key=lambda d: digest(d)),
            "skipped": skipped,
            "coverage": [
                {"class": k, "indexed": v["indexed"], "skipped": v["skipped"]}
                for k, v in sorted(coverage.items())
            ],
            "unresolved_paths": linked.unresolved,
            "limitations": [
                "Static lexical index: macros are not expanded and types are not inferred.",
                "Method calls are matched by name only and marked name-only.",
                "An edge shows a textual reference, not that the code runs or is correct.",
            ],
        },
        Outward(linked.names, linked.crates, linked.libraries, linked.rust_declarations),
    )


@dataclass(frozen=True)
class Refresh:
    index: Index
    extracted: tuple[str, ...]
    changes: dict


def refresh(
    previous: Index,
    source: Source,
    cache: FactCache,
    chosen: dict | None = None,
    scope: str | None = None,
) -> Refresh:
    """Re-extract changed blobs only, relink, and report what became invalid."""
    if source.repo_id != previous.document["repository"]["id"]:
        raise ContractError("repository_mismatch")
    cache.extracted = []
    current = build(
        source, chosen or previous.document["selection"], cache, scope or previous.document["scope"]
    )
    cache.keep(source.entries)
    return Refresh(current, tuple(cache.extracted), compare(previous, current))


def dependents(index: Index, seeds: set[str], possible: bool = True) -> set[str]:
    """Everything that transitively depends on the seeds, excluding the seeds."""
    seen, queue = set(seeds), deque(sorted(seeds))
    while queue:
        for edge in index.incoming(queue.popleft()):
            if edge["kind"] in _STRUCTURAL or (not possible and edge["confidence"] == NAME_ONLY):
                continue
            if edge["source"] not in seen:
                seen.add(edge["source"])
                queue.append(edge["source"])
    return seen - set(seeds)


def compare(old: Index, new: Index) -> dict:
    """Classify symbol changes and compute what they invalidate.

    `invalidated` follows resolved and ambiguous edges. `possibly_invalidated`
    also follows method names, and is a superset a cautious consumer should use.
    """
    before, after = old.symbols, new.symbols
    deleted, added = set(before) - set(after), set(after) - set(before)
    changed, switched, moved = set(), set(), set()
    for key in set(before) & set(after):
        a, b = before[key], after[key]
        if (a["digest"], a["cfg"], a["kind"]) != (b["digest"], b["cfg"], b["kind"]):
            changed.add(key)
        elif a["active"] != b["active"]:
            switched.add(key)
        elif (a["path"], a["blob"], a["span"]) != (b["path"], b["blob"], b["span"]):
            moved.add(key)

    def edges(index):
        out = defaultdict(set)
        for e in index.document["edges"]:
            if e["kind"] not in _STRUCTURAL:
                out[e["source"]].add((e["target"], e["kind"], e["confidence"]))
        return out

    a, b = edges(old), edges(new)
    rebound = {
        k
        for k in set(before) & set(after)
        if a[k] != b[k] or before[k]["external"] != after[k]["external"]
    }
    rebound -= changed | switched
    interface = {
        key
        for key in changed
        if (before[key]["public"] or after[key]["public"])
        and (before[key]["signature"], before[key]["public"])
        != (after[key]["signature"], after[key]["public"])
    } | {key for key in deleted if before[key]["public"]}
    renamed = []
    shapes = defaultdict(list)
    for key in sorted(added):
        if after[key]["shape"]:
            shapes[(after[key]["kind"], after[key]["shape"])].append(key)
    for key in sorted(deleted):
        rows = shapes.get((before[key]["kind"], before[key]["shape"]), [])
        renamed += [{"from": key, "to": target, "unique": len(rows) == 1} for target in rows]
    seeds = changed | switched | deleted | added | rebound

    # The old graph is enough: an edge that exists only in the new one makes its
    # source `rebound`, so that source is already a seed.
    known = seeds & set(before)
    sure = dependents(old, known, possible=False) - seeds
    maybe = dependents(old, known) - seeds
    return {
        "from": old.document["repository"],
        "to": new.document["repository"],
        "added": sorted(added),
        "deleted": sorted(deleted),
        "changed": sorted(changed),
        "activation_changed": sorted(switched),
        "rebound": sorted(rebound),
        "relocated": sorted(moved),
        "interface_changed": sorted(interface),
        "rename_candidates": renamed,
        "invalidated": sorted(sure),
        "possibly_invalidated": sorted(maybe - sure),
    }


def stale_keys(changes: dict) -> set[str]:
    """Keys whose cached answers, embeddings and summaries must be dropped.

    Relocated symbols are included: their meaning is unchanged but every cited
    blob or line is not.
    """
    return set().union(
        *(
            changes[name]
            for name in (
                "added",
                "deleted",
                "changed",
                "activation_changed",
                "rebound",
                "relocated",
                "invalidated",
                "possibly_invalidated",
            )
        )
    )


class RefTracker:
    """Head of each ref per repository. Overlays never replace main."""

    def __init__(self):
        self._heads: dict[tuple[str, str], str] = {}
        self.events: list[dict] = []

    def observe(self, repo: str, ref: str, commit: str, ancestors: set[str]) -> str:
        """`ancestors` holds the commits known to precede `commit`."""
        previous = self._heads.get((repo, ref))
        if previous == commit:
            return "unchanged"
        event = (
            "created"
            if previous is None
            else "advanced"
            if previous in ancestors
            else "force-pushed"
        )
        self._heads[(repo, ref)] = commit
        self.events.append(
            {"repo": repo, "ref": ref, "from": previous, "to": commit, "event": event}
        )
        return event

    def is_current(self, repo: str, ref: str, commit: str) -> bool:
        return self._heads.get((repo, ref)) == commit


class IndexSet:
    """Indexes by repository and scope. Lookups must name the scope."""

    def __init__(self):
        self._rows: dict[tuple[str, str], Index] = {}

    def put(self, index: Index) -> None:
        self._rows[(index.document["repository"]["id"], index.document["scope"])] = index

    def get(self, repo: str, scope: str = "main") -> Index | None:
        return self._rows.get((repo, scope))

    def find(self, name: str, scope: str = "main") -> list[dict]:
        return [
            index.citation(symbol["key"])
            for (_, at), index in sorted(self._rows.items())
            if at == scope
            for symbol in index.find(name)
        ]
