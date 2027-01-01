"""Pinned revisions, and the part of each that one caller may read.

Every view is built from the readable files alone, as if the others did not exist. So nothing about
an unreadable file can reach an answer: not its text, path or symbols, and not through a count.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any

import claim_graph
from fzkml_common import ContractError, canonical, sha256
from repo_index import FactCache, Index, RefTracker, across, compare
from repo_index import build as build_index
from repo_index.source import Entry, Source, object_id
from repo_index.text import split_lines
from spec_graph import Contract, Graph, Obligation, Rule
from spec_graph import build as build_spec

if TYPE_CHECKING:
    from .imports import PinImports

MAIN = "main"
KEPT_VIEWS = 16


@dataclass(frozen=True)
class Place:
    """Where a claim graph node is written down. Its rights are the rights of this file."""

    path: str
    symbol: str | None = None
    """Full symbol key. Without one the node stands for the whole file."""
    span: tuple[int, int] | None = None
    """Lines to cite when there is no symbol."""


@dataclass(frozen=True)
class Specs:
    """What to read as specification, as ``spec_graph.build`` takes it."""

    contracts: tuple[Contract, ...] = ()
    rules: tuple[Rule, ...] = ()
    obligations: tuple[Obligation, ...] = ()

    def readable(self, paths: frozenset[str]) -> Specs:
        contracts = tuple(item for item in self.contracts if item.path in paths)
        known = {item.id for item in contracts}
        rules = tuple(r for r in self.rules if r.path in paths and r.contract in known)
        ids = {rule.id for rule in rules}
        obligations = tuple(
            Obligation(
                item.contract, item.name, item.statement, item.depends,
                tuple(pair for pair in item.discharged if pair[0] in ids),
            )
            for item in self.obligations
            if item.contract in known
        )
        return Specs(contracts, rules, obligations)


@dataclass(frozen=True)
class Claims:
    """A claim graph and where each of its nodes is written down."""

    graph: claim_graph.Graph
    places: Mapping[str, Place]

    def __post_init__(self) -> None:
        if set(self.graph.nodes) != set(self.places):
            raise ContractError("claim_without_source")


@dataclass(frozen=True)
class Revision:
    """One commit, registered by the operator. Nothing in it comes from a request."""

    source: Source
    identities: Mapping[str, str]
    """Source identity (#8) by path. A file without one can be read by nobody."""
    selection: dict[str, Any] | None = None
    specs: Specs = Specs()
    claims: Claims | None = None


class _Readable:
    """A commit reduced to some of its files. Every blob is hashed again when it is read."""

    def __init__(self, source: Source, paths: frozenset[str]) -> None:
        self.repo_id, self.commit, self.tree = source.repo_id, source.commit, source.tree
        self.entries: tuple[Entry, ...] = tuple(e for e in source.entries if e.path in paths)
        self._read = source.blob

    def blob(self, oid: str) -> bytes:
        body = self._read(oid)
        if object_id("blob", body) != oid:
            raise ContractError("object_mismatch", "blob")
        return body


@dataclass
class View:
    """What one caller may read of one commit, indexed."""

    source: _Readable
    index: Index
    spec: Graph | None
    spec_failed: bool
    hidden_subjects: frozenset[tuple[str, str]]
    """Contract and subject of rules left out. Their traces must not look complete."""
    unsure: frozenset[str]
    """Obligations registered with a rule or contract that was left out."""
    claims: Claims | None
    paths: frozenset[str]
    _lines: dict[str, list[str]] = field(default_factory=dict)

    @cached_property
    def blobs(self) -> dict[str, str]:
        return {entry.path: entry.oid for entry in self.source.entries}

    @cached_property
    def modes(self) -> dict[str, str]:
        return {entry.path: entry.mode for entry in self.source.entries}

    def lines(self, path: str) -> list[str]:
        if path not in self._lines:
            if path not in self.blobs:
                raise ContractError("citation_mismatch")
            body = self.source.blob(self.blobs[path])
            self._lines[path] = split_lines(body.decode("utf-8", "replace"))
        return self._lines[path]


class Workspace:
    """Everything the operator made available. Rights are asked for separately, every time."""

    def __init__(self, controller: Callable[[str], str | None] = lambda author: None) -> None:
        self.refs = RefTracker()
        self.controller = controller
        """Who stands behind an author. Needed to tell a rerun by others from one by the same."""
        self._revisions: dict[tuple[str, str], Revision] = {}
        self._views: OrderedDict[tuple[str, str, str], View] = OrderedDict()
        self._changes: dict[tuple[str, str], dict[str, Any]] = {}
        self._links: dict[tuple[str, ...], dict[str, Any]] = {}
        self._facts = FactCache()
        self._revision = 0
        self._pin_imports: dict[tuple[str, str, str], PinImports] = {}
        self.built = 0
        """Views built so far. Tests and the benchmark read it."""

    def add(self, revision: Revision) -> None:
        key = (revision.source.repo_id, revision.source.commit)
        if key in self._revisions:
            raise ContractError("revision_already_added")
        self._revisions[key] = revision
        self._revision += 1

    def register_imports(self, commit: str, entry: PinImports) -> None:
        """Attach a producer graph to an exact consumer revision, never to a moving ref."""
        if self.get(entry.consumer, commit) is None:
            raise ContractError("unknown_revision")
        prefix = f"{entry.folder}/upstream/"
        for repository, revision, folder in self._pin_imports:
            if (repository, revision) != (entry.consumer, commit) or folder == entry.folder:
                continue
            other = f"{folder}/upstream/"
            if prefix.startswith(other) or other.startswith(prefix):
                raise ContractError("ambiguous_import_mapping")
        self._pin_imports[entry.consumer, commit, entry.folder] = deepcopy(entry)
        self._revision += 1

    def imports(self, view: View) -> tuple[PinImports, ...]:
        """Registered folders for this exact consumer revision."""
        return tuple(self._pin_imports[key] for key in sorted(self._pin_imports)
                     if key[:2] == (view.source.repo_id, view.source.commit))

    def withdraw(self, repository: str, commit: str) -> None:
        """Forget a commit and everything computed from it."""
        self._revisions.pop((repository, commit), None)
        self._pin_imports = {key: entry for key, entry in self._pin_imports.items()
                             if key[:2] != (repository, commit)}
        self._revision += 1
        self._views = OrderedDict(
            (key, view) for key, view in self._views.items() if key[:2] != (repository, commit)
        )
        self._changes.clear()
        self._links.clear()

    @property
    def revision(self) -> tuple[int, int]:
        """Version of the registered graphs and the tracked ref state, for one workspace."""
        return self._revision, len(self.refs.events)

    def get(self, repository: str, commit: str) -> Revision | None:
        return self._revisions.get((repository, commit))

    def forget_views(self) -> None:
        self._views.clear()
        self._changes.clear()
        self._links.clear()

    def view(self, revision: Revision, paths: frozenset[str]) -> View:
        """The revision as seen by somebody who may read exactly these paths."""
        source = revision.source
        key = (source.repo_id, source.commit, sha256(canonical(sorted(paths))))
        if key not in self._views:
            self._views[key] = self._build(revision, paths)
            self.built += 1
            while len(self._views) > KEPT_VIEWS:
                self._views.popitem(last=False)
        self._views.move_to_end(key)
        return self._views[key]

    def _build(self, revision: Revision, paths: frozenset[str]) -> View:
        source = _Readable(revision.source, paths)
        index = build_index(source, revision.selection, self._facts)
        specs, graph, failed = revision.specs.readable(paths), None, False
        if specs.contracts:
            try:
                graph = build_spec(source, specs.contracts, specs.rules, specs.obligations)
            except ContractError as error:
                if error.code != "contract_not_found":
                    raise
                failed = True
        kept = {rule.id for rule in specs.rules}
        hidden = frozenset(
            (rule.contract, about)
            for rule in revision.specs.rules
            if rule.id not in kept
            for about in (rule.about, *rule.covers)
        )
        contracts = {contract.id for contract in specs.contracts}
        left_out = {(r.contract, r.about) for r in revision.specs.rules
                    if r.role is None and r.id not in kept}
        unsure = frozenset(
            item.id for item in revision.specs.obligations
            if item.contract not in contracts
            or any((item.contract, about) in left_out for about in item.depends)
            or any(node not in kept for node, _ in item.discharged)
        )
        return View(source, index, graph, failed, hidden, unsure, revision.claims, paths)

    def changes(self, old: View, new: View) -> dict[str, Any]:
        """``repo_index.compare`` of two views, kept while neither is forgotten."""
        key = (old.index.digest, new.index.digest)
        if key not in self._changes:
            if len(self._changes) >= KEPT_VIEWS:
                self._changes.clear()
            self._changes[key] = compare(old.index, new.index)
        return self._changes[key]

    def links(self, views: list[View]) -> dict[str, Any]:
        """``repo_index.across`` of one view per repository. It sees readable files only."""
        key = tuple(sorted(view.index.digest for view in views))
        if key not in self._links:
            if len(self._links) >= KEPT_VIEWS:
                self._links.clear()
            self._links[key] = across([view.index for view in views])
        return self._links[key]
