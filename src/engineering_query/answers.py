"""One function per question. Each reads views only, so it cannot name what the caller may not read."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import claim_graph
import spec_graph
from claim_graph.assess import assess
from fzkml_common import ContractError
from repo_index import repository_of
from repo_index.impact import chains

from . import imports
from .citations import cite, cite_symbol, resolve
from .workspace import Claims, Place, View, Workspace

Item = dict[str, Any]
MAX_ITEMS, MAX_TEXT, MAX_FINDINGS, MAX_LIMITATIONS = 400, 8000, 200, 12
_DOCUMENTS = {
    "adr", "document", "section", "specification", "json-document", "json-schema",
    "schema-definition", "workflow", "workflow-job",
}
_TESTS = {"fn", "function", "method"}
_CHANGED = ("changed", "deleted", "added", "activation_changed", "rebound")
_ORDER = (
    "definition", "candidate", "claim", "rule", "before", "after", "specification", "rule_place",
    "evidence", "counter_evidence", "test", "caller", "dependency", "document",
)
ALWAYS = (
    "Covers only what this caller may read. Anything else is neither listed nor counted.",
    "Static text analysis: no macro is expanded, no type is inferred, and no code or test was run.",
    "An item shows where something is written, not that it is correct.",
)
_EVIDENCE = "A supported claim is not an accepted one. That needs an independent review."


class Abstain(Exception):
    """The question is not answered. Items already found may still be listed."""

    def __init__(self, reason: str, found: Found | None = None) -> None:
        super().__init__(reason)
        self.reason, self.found = reason, found


@dataclass
class Found:
    symbol: str | None = None
    items: list[tuple[Item, View]] = field(default_factory=list)
    findings: Counter[tuple[str, str | None]] = field(default_factory=Counter)
    limitations: list[str] = field(default_factory=list)
    import_graphs: set[str] = field(default_factory=set)

    def note(self, code: str, subject: str | None = None, count: int = 1) -> None:
        if count:
            key = (_code(code), subject)
            # The same finding about the same thing is one finding, however often it comes up.
            self.findings[key] = max(self.findings[key], count) if subject else (
                self.findings[key] + count
            )

    def add(
        self, view: View, role: str, status: str, kind: str, subject: str,
        citation: dict[str, Any], about: str | None = None, notes: Iterable[str] = (),
        quote: bool = False,
    ) -> None:
        text, notes = None, {_code(note) for note in notes}
        if quote:
            text = resolve(view, citation)
            if not text.strip() or len(text) > MAX_TEXT:
                text, notes = None, notes | {"text_left_out"}
        self.items.append((
            {
                "role": role, "status": _code(status), "kind": kind, "subject": subject,
                "about": about, "notes": sorted(notes), "citation": citation, "source": "",
                "text": text,
            },
            view,
        ))

    def symbol_item(
        self, view: View, role: str, key: str, status: str, about: str | None = None,
        notes: Iterable[str] = (), quote: bool = False,
    ) -> None:
        try:
            citation = cite_symbol(view, key)
        except ContractError as error:
            if error.code != "empty_file":
                raise
            self.note("nothing_to_cite")
            return
        kind = view.index.symbols[key]["kind"]
        self.add(view, role, status, kind, key, citation, about, notes, quote)

    def finish(self) -> list[tuple[Item, View]]:
        """Put items in one fixed order and cut the list, saying so. Call it once."""

        def rank(row: tuple[Item, View]) -> tuple[Any, ...]:
            item = row[0]
            cited = item["citation"]
            return (
                _ORDER.index(item["role"]), item["about"] or "", item["subject"],
                cited["repository"], cited["commit"], cited["path"], cited["span"], item["notes"],
            )

        self.items.sort(key=rank)
        if len(self.items) > MAX_ITEMS:
            def group(item: Item) -> str | None:
                if item["kind"] == "imported_file":
                    return item["subject"]
                return item["about"] if "imported_file" in item["notes"] else None

            sizes = Counter(group(item) for item, _ in self.items)
            included: dict[str, bool] = {}
            rows, available = [], MAX_ITEMS
            for item, view in self.items:
                key = group(item)
                if key is not None:
                    if key not in included:
                        included[key] = sizes[key] <= available
                        if included[key]:
                            available -= sizes[key]
                    if included[key]:
                        rows.append((item, view))
                elif available:
                    rows.append((item, view))
                    available -= 1
            self.note("items_left_out", None, len(self.items) - len(rows))
            self.items = rows
            for key in list(self.findings):
                if key[1] in included and not included[key[1]]:
                    del self.findings[key]
        told = sorted(set(self.limitations))
        self.note("limitations_left_out", None, max(0, len(told) - MAX_LIMITATIONS))
        self.limitations = told[:MAX_LIMITATIONS]
        return self.items

    def rows(self) -> list[dict[str, Any]]:
        rows = sorted(self.findings.items(), key=lambda row: (row[0][0], row[0][1] or ""))
        shown = [{"code": c, "subject": s, "count": n} for (c, s), n in rows[:MAX_FINDINGS - 1]]
        if len(rows) >= MAX_FINDINGS:
            left = len(rows) - len(shown)
            shown.append({"code": "findings_left_out", "subject": None, "count": left})
        return shown


@dataclass
class Case:
    """One request with the views its caller may see."""

    workspace: Workspace
    symbol: str | None
    heads: dict[str, View]
    bases: dict[str, View]
    now: str
    is_revoked: Callable[[str], bool]

    def locate(self) -> tuple[str, str]:
        """The one symbol meant. Two candidates, in one repository or in two, are an abstention."""
        assert self.symbol is not None
        for views in (self.heads, self.bases):
            rows = [
                (name, symbol["key"])
                for name, view in sorted(views.items())
                for symbol in view.index.find(self.symbol)
            ]
            if len(rows) == 1:
                return rows[0]
            if rows:
                found = Found()
                for name, key in rows:
                    active = views[name].index.symbols[key]["active"]
                    found.symbol_item(views[name], "candidate", key, active)
                raise Abstain("ambiguous_symbol", found)
        raise Abstain("no_readable_answer")

    def pair(self, name: str) -> tuple[View, View]:
        if name not in self.bases or name not in self.heads:
            raise Abstain("no_base_revision")
        return self.bases[name], self.heads[name]

    def spec(self, name: str, found: Found) -> spec_graph.Graph | None:
        """The rules at the head. With a base, its mappings are kept, so a joint change is stale."""
        head, base = self.heads[name], self.bases.get(name)
        if head.spec_failed or (base and base.spec_failed):
            found.note("specification_not_read")
        if head.spec is None or base is None or base.spec is None:
            return head.spec
        return spec_graph.carry(base.spec, head.spec)


def definition(case: Case) -> Found:
    name, key = case.locate()
    view = _head(case, name, key)
    found, symbol = Found(key), view.index.symbols[key]
    notes = [word for word in ("public", "test") if symbol[word]]
    found.symbol_item(view, "definition", key, symbol["active"], notes=notes, quote=True)
    return found


def specifications(case: Case) -> Found:
    name, key = case.locate()
    view, found = _head(case, name, key), Found(key)
    _documents(view, key, found)
    _rules(case, name, key, found)
    return found


def dependencies(case: Case) -> Found:
    name, key = case.locate()
    view, found = _head(case, name, key), Found(key)
    edges: dict[str, list[dict[str, str]]] = defaultdict(list)
    for edge in view.index.outgoing(key):
        if edge["kind"] == "contains":
            continue
        if edge["confidence"] == "name-only":
            found.note("matched_by_name_only")
        else:
            edges[edge["target"]].append(edge)
    for target, rows in edges.items():
        status = min((row["confidence"] for row in rows), key=("resolved", "ambiguous").index)
        found.symbol_item(view, "dependency", target, status, key, {row["kind"] for row in rows})
    _uses(case, view, key, found)
    _packages(case, view, view.index.symbols[key]["path"], found)
    _pin_imports(case, found, (name, {key}))
    return found


def affected(case: Case) -> Found:
    name, key = case.locate()
    view, found = _head(case, name, key), Found(key)
    reached = _dependents(view, None, {key}, found)
    _pin_imports(case, found, (name, reached), callers=True)
    if not any(item["role"] == "test" for item, _ in found.items):
        found.note("no_test_found", key)
    _other_repositories(case, name, reached, found)
    return found


def evidence(case: Case) -> Found:
    claims = _named_claims(case)
    if claims:
        name, wanted = claims
        found = Found(wanted)
        states = [_claim(case, case.heads[name], wanted, found)]
    else:
        name, key = case.locate()
        view, found = _head(case, name, key), Found(key)
        states = [_claim(case, view, item, found) for item in _claims_about(view, key)]
    found.limitations.append(_EVIDENCE)
    if states and "supported" not in states:
        reason = "claim_contradicted" if "contradicted" in states else "claim_not_supported"
        raise Abstain(reason, found)
    return found


def changes(case: Case) -> Found:
    if case.symbol is None:
        found = Found()
        for name in _comparable(case):
            _all_changes(case, name, found)
            _changed_rules(case, name, None, found)
        return found
    name, key = case.locate()
    found = Found(key)
    old, new, _ = _one_change(case, name, key, found, quote=True)
    _changed_rules(case, name, (old, new), found)
    return found


def regression(case: Case) -> Found:
    if case.symbol is None:
        found = Found()
        for name in _comparable(case):
            old, new = case.pair(name)
            rows = case.workspace.changes(old, new)
            moved = {key for kind in _CHANGED for key in rows[kind]}
            _other_repositories(case, name, _dependents(new, old, moved, found), found)
            for key in rows["deleted"]:
                symbol = old.index.symbols[key]
                if symbol["test"] and symbol["kind"] in _TESTS:
                    found.symbol_item(old, "test", key, "deleted")
                    found.note("test_removed", key)
            _changed_rules(case, name, None, found)
        _pin_imports(case, found, None, compare=True, callers=True)
        return found
    name, key = case.locate()
    found = Found(key)
    before, after, state = _one_change(case, name, key, found)
    old, new = case.pair(name)
    # The symbol can stand still while a rule it implements, or code it uses, moves.
    _changed_rules(case, name, (before, after), found)
    ruled = any(item["role"] == "rule" for item, _ in found.items)
    _pin_imports(case, found, (name, {k for k in (before, after) if k}), compare=True, callers=True)
    if state in ("unchanged", "relocated") and not found.findings and not ruled:
        found.note("no_change_found", key)
        return found
    reached = _dependents(new, old, {k for k in (before, after) if k}, found)
    if after and not any(
        item["role"] == "test" and item["status"] != "deleted" for item, _ in found.items
    ):
        found.note("no_test_found", after)
    resting = set(_claims_about(new, after)) if after else set()
    resting |= set(_claims_about(old, before)) if before else set()
    now_readable = _readable(new)
    for item in sorted(resting & set(now_readable[0].nodes) if now_readable else ()):
        _claim(case, new, item, found, brief=True)
    _other_repositories(case, name, reached, found)
    return found


def gaps(case: Case) -> Found:
    name, key = case.locate()
    view, found = _head(case, name, key), Found(key)
    symbol = view.index.symbols[key]
    found.symbol_item(view, "definition", key, symbol["active"])
    if symbol["active"] != "active":
        found.note("conditional_code", key)
    if not view.index.tests_for(key):
        found.note("no_test_found", key)
    elif not view.index.asserted_in(key):
        found.note("no_assertion_found", key)
    found.note(
        "matched_by_name_only", key,
        sum(edge["confidence"] == "name-only" for edge in view.index.incoming(key)),
    )
    held = Found()
    _documents(view, key, held)
    rules = _rules(case, name, key, found, only_broken=True)
    if not held.items and not rules:
        found.note("no_specification_found", key)
    claims = _claims_about(view, key)
    if not claims:
        found.note("no_claim_found", key)
    for item in claims:
        _claim(case, view, item, found, brief=True, only_broken=True)
    found.note(
        "file_not_parsed", None,
        sum("error" in row["reason"] for row in view.index.document["skipped"]),
    )
    return found


QUESTIONS: dict[str, Callable[[Case], Found]] = {
    "definition": definition,
    "specifications": specifications,
    "dependencies": dependencies,
    "affected": affected,
    "evidence": evidence,
    "changes": changes,
    "regression": regression,
    "gaps": gaps,
}
WITHOUT_SYMBOL = {"changes", "regression"}


# Symbols and references


def _head(case: Case, name: str, key: str) -> View:
    view = case.heads.get(name)
    if view is None or key not in view.index.symbols:
        raise Abstain("only_in_base_revision")
    return view


def _documents(view: View, key: str, found: Found) -> None:
    """Sections that name the symbol, and documents that only name its file."""
    symbols = view.index.symbols
    rows: dict[str, tuple[str, str]] = {}
    home = f"{view.source.repo_id}#file:{symbols[key]['path']}"
    for target, note in ((home, "names_the_file_only"), (key, "names_the_symbol")):
        for edge in view.index.incoming(target):
            if symbols[edge["source"]]["kind"] in _DOCUMENTS and edge["confidence"] != "name-only":
                rows[edge["source"]] = (edge["confidence"], note)
    divided = {symbols[item]["path"] for item in rows if symbols[item]["kind"] == "section"}
    for item, (confidence, note) in rows.items():
        if "#doc:" in item and symbols[item]["path"] in divided:
            continue  # Its section says it more exactly.
        found.symbol_item(view, "specification", item, confidence, key, [note], quote=True)


def _dependents(
    view: View, old: View | None, seeds: set[str], found: Found,
    linked: dict[str, dict[str, Any]] | None = None,
) -> set[str]:
    """Everything that rests on the seeds. Returns the seeds and what rests on them for certain
    enough to follow into another repository. ``linked`` says how seeds there were reached."""
    sure, first = set(seeds), old or view
    reached = chains(first.index, seeds, view.index if old else None)
    for key, (confidence, steps) in reached.items():
        if confidence == "name-only":
            found.note("matched_by_name_only")
            continue
        sure.add(key)
        if linked and linked[steps[-1]["target"]]["confidence"] != "resolved":
            confidence = "ambiguous"  # A chain is no surer than its first step.
        kept = key in view.index.symbols
        where = view if kept else first
        symbol = where.index.symbols[key]
        role = "document" if symbol["kind"] in _DOCUMENTS else "caller"
        if symbol["test"] and symbol["kind"] in _TESTS:
            role = "test"
            if not kept:
                found.note("test_removed", key)
        status = confidence if kept else "deleted"
        notes = {steps[0]["kind"]} | ({"other_repository"} if linked else set())
        found.symbol_item(where, role, key, status, steps[0]["target"], notes)
    return sure


# Packages and other repositories


def _pin(case: Case, view: View, row: dict[str, Any]) -> tuple[str, str] | None:
    """The other repository of this request that a dependency points to, and how it is pinned."""
    if row["system"] != "cargo" or not row["source"]:
        return None
    name = repository_of(row["source"])
    other = case.heads.get(name)
    if other is None or other is view:
        return None
    states = {
        pin["state"] for pin in case.workspace.links([view, other])["pins"]
        if (pin["path"], pin["section"], pin["package"], pin["repository"])
        == (row["path"], row["section"], row["name"], view.source.repo_id)
    }
    return name, states.pop() if len(states) == 1 else "pins_disagree"


def _uses(case: Case, view: View, key: str, found: Found) -> None:
    """What this symbol uses in the other repositories of the request."""
    others = {name: other for name, other in case.heads.items() if other is not view}
    if not others:
        return
    linked = case.workspace.links([view, *others.values()])
    for use in linked["uses"]:
        if use["source"] == key:
            _linked_item(others[use["target"].split("#", 1)[0]], "dependency", use["target"], use, key, found)
    for gap in linked["gaps"]:
        if gap["source"] == key:
            _gap(gap, gap["name"], found)


def _pin_imports(
    case: Case, found: Found, selection: tuple[str, set[str]] | None, *,
    compare: bool = False, callers: bool = False,
) -> None:
    views = {(name, view.source.commit): view for mapping in (case.bases, case.heads)
             for name, view in mapping.items()}
    for name, head in sorted(case.heads.items()):
        for entry in case.workspace.imports(head):
            pin = imports.checked_pin(entry, head, case.is_revoked)
            if pin is None:
                continue
            upstream = views.get((entry.upstream, pin.upstream))
            paths = _import_paths(case, pin, selection)
            current = {row.path: row for row in imports.relations(pin, upstream, paths)} if upstream else {}
            previous: dict[str, imports.Relation] = {}
            if compare and (base := case.bases.get(name)) is not None:
                for prior_entry in case.workspace.imports(base):
                    if (prior_entry.folder, prior_entry.upstream) != (entry.folder, entry.upstream):
                        continue
                    prior = imports.checked_pin(prior_entry, base, case.is_revoked)
                    if prior is not None and (old := views.get((entry.upstream, prior.upstream))) is not None:
                        paths = _import_paths(case, prior, selection)
                        for relation in imports.relations(prior, old, paths):
                            path = relation.path
                            if path not in pin.inventory:
                                _import_items(case, found, relation, None, False, removed_at=pin)
                            elif path in current and (prior.upstream, relation.target.digest) != (
                                pin.upstream, current[path].target.digest,
                            ):
                                previous[path] = relation
            newer = case.heads.get(entry.upstream) if compare else None
            for path, relation in current.items():
                _import_items(case, found, relation, newer, callers, previous=previous.get(path))


def _import_paths(case: Case, pin: imports.Pin, selection: tuple[str, set[str]] | None) -> set[str]:
    if selection is None:
        return set(pin.inventory)
    name, keys = selection
    if name not in {pin.entry.consumer, pin.entry.upstream}:
        return set()
    paths = {view.index.symbols[key]["path"] for mapping in (case.bases, case.heads)
             if (view := mapping.get(name)) is not None for key in keys if key in view.index.symbols}
    if name == pin.entry.consumer:
        prefix = f"{pin.entry.folder}/upstream/"
        return {path.removeprefix(prefix) for path in paths if path.startswith(prefix)}
    return paths


def _import_items(
    case: Case, found: Found, relation: imports.Relation, newer: View | None, callers: bool, *,
    removed_at: imports.Pin | None = None, previous: imports.Relation | None = None,
) -> None:
    subject, pin = relation.subject, relation.pin
    status = "current_consumption"
    if removed_at is not None:
        status = "previous_consumption"
    elif relation.source.digest != relation.target.digest:
        status = "unknown"
    seen = {(item["subject"], item["status"]) for item, _ in found.items if item["kind"] == "imported_file"}
    if (subject, status) in seen:
        return
    found.import_graphs.add(pin.entry.record["envelope"]["digest"])
    _import_citations(found, relation, subject, status)
    if previous is not None:
        found.import_graphs.add(previous.pin.entry.record["envelope"]["digest"])
        former = "previous_consumption" if previous.source.digest == previous.target.digest else "unknown"
        _import_citations(found, previous, subject, former, prior=True)
        if previous.pin.upstream != pin.upstream:
            found.note("import_pin_changed", subject)
        if previous.target.digest != relation.target.digest:
            found.note("imported_copy_changed", subject)
    if removed_at is not None:
        found.import_graphs.add(removed_at.entry.record["envelope"]["digest"])
        for file, line, slot in ((removed_at.manifest, removed_at.line, "new_pin_manifest"),
                                 (removed_at.sums, 1, "new_import_manifest")):
            found.add(file.view, "dependency", "removed_from_import_manifest", "imported_file", subject,
                      file.citation(subject, line), found.symbol, [slot])
        return
    if status != "current_consumption":
        return
    if newer is not None and newer.source.commit != pin.upstream:
        other = imports.candidate(relation, newer)
        if other is not None:
            code = "candidate_bytes_changed" if other.digest != relation.source.digest else "candidate_same_bytes"
            found.add(other.view, "dependency", "hypothetical_upgrade", "imported_file", subject,
                      other.citation(subject), found.symbol, [code])
            for file, kind, review_state in imports.projected_impact(relation, other, case.now, case.is_revoked):
                role = "test" if kind == "verification_scope" else "evidence"
                found.add(file.view, role, review_state, "imported_file", subject,
                          file.citation(subject), found.symbol, [kind])
    if callers:
        # Seed consumer traversal from the exact copied definition in this file.
        # A same-name definition elsewhere or a differentiated copy supplies no edge.
        names = {row["name"] for key, row in relation.source.view.index.symbols.items()
                 if row["path"] == relation.path and row["kind"] in {"fn", "method"}
                 and (found.symbol is None or key == found.symbol)}
        seeds = {key for key, row in pin.view.index.symbols.items() if row["path"] == relation.target.path
                 and row["kind"] in {"fn", "method"} and row["name"] in names}
        if seeds:
            related = Found()
            _dependents(pin.view, None, seeds, related)
            seen_citations = {(item["role"], item["subject"], item["citation"]["commit"])
                              for item, _ in found.items}
            for item, view in related.items:
                key = (item["role"], item["subject"], item["citation"]["commit"])
                if key not in seen_citations and item["status"] == "resolved":
                    found.add(view, item["role"], item["status"], item["kind"], item["subject"],
                              item["citation"], subject, [*item["notes"], "imported_file"])
                    seen_citations.add(key)


def _import_citations(
    found: Found, relation: imports.Relation, subject: str, status: str, *, prior: bool = False,
) -> None:
    pin = relation.pin
    for file, line, slot in (
        (pin.manifest, pin.line, "pin_manifest"),
        (pin.sums, pin.inventory[relation.path][1], "import_checksum"),
        (relation.source, 1, "upstream_file"),
        (relation.target, 1, "imported_copy"),
    ):
        notes = [f"prior_{slot}" if prior else slot]
        if status == "unknown":
            notes.append("imported_bytes_differ")
        found.add(file.view, "dependency", status, "imported_file", subject, file.citation(subject, line),
                  found.symbol, notes)


def _gap(gap: dict[str, Any], subject: str, found: Found) -> None:
    found.note("cross_repository_use_not_resolved", subject)
    if gap["reason"] != "not_found":
        found.note("cross_repository_version_mismatch", subject)


def _linked_item(
    view: View, role: str, item: str, use: dict[str, Any], about: str, found: Found
) -> None:
    notes = {"other_repository", "references"}
    if use["active"] != "active":
        notes.add("target_not_known_active")
    found.symbol_item(view, role, item, use["confidence"], about, notes)


def _packages(case: Case, view: View, path: str, found: Found) -> None:
    """What the manifest above this file declares."""
    rows = [
        row for row in view.index.document["dependencies"]
        if row["system"] == "cargo" and path.startswith(row["path"].removesuffix("Cargo.toml"))
        and row["path"].endswith("Cargo.toml")
    ]
    nearest = max((row["path"] for row in rows), key=len, default=None)
    for row in rows:
        if row["path"] != nearest:
            continue
        word = re.compile(rf"(?<![\w-]){re.escape(row['name'])}(?![\w-])")
        lines = view.lines(row["path"])
        at = next(
            (n for n, line in enumerate(lines, 1)
             if word.search(line) and not re.match(r"\s*(name|#)", line)), None,
        )
        if at is None:
            found.note("declaration_not_located", row["name"])
            continue
        pin = _pin(case, view, row)
        status = pin[1] if pin else "declared"
        if status in ("not_pinned", "pinned_elsewhere", "pins_disagree"):
            found.note("cross_repository_use_not_resolved", row["name"])
            code = {"pinned_elsewhere": "cross_repository_version_mismatch"}.get(status, status)
            found.note(code, row["name"])
        found.add(view, "dependency", status, "package", row["name"],
                  cite(view, row["path"], (at, at), row["name"]), pin and pin[0], [row["section"]])


def _other_repositories(case: Case, name: str, seeds: set[str], found: Found) -> None:
    """Who in the other repositories uses one of these symbols, at the commit that they pin.

    With a base, a repository that still pins the base is judged against the base: its users are
    the ones that an upgrade would touch. Where a use cannot be linked, a finding says so.
    """
    others = {other: view for other, view in sorted(case.heads.items()) if other != name}
    sides = [views[name] for views in (case.heads, case.bases) if name in views]
    for other, view in others.items():
        linked = [case.workspace.links([side, view]) for side in sides]
        held = [
            [pin for pin in rows["pins"] if (pin["repository"], pin["target"]) == (other, name)]
            for rows in linked
        ]
        followed = any(pin["state"] == "pinned_here" for pins in held for pin in pins)
        for pin in held[0]:
            if pin["state"] != "pinned_here":
                found.note("cross_repository_version_mismatch", f"{other}:{pin['owner']}")
                if not followed:
                    found.note("cross_repository_use_not_resolved", f"{other}:{pin['owner']}")
        for rows in linked:
            if any(gap["repository"] == name and gap["source"].startswith(f"{other}#")
                   and gap["reason"] == "not_found" for gap in rows["gaps"]):
                found.note("cross_repository_use_not_resolved", other)
            _linked_users(view, [use for use in rows["uses"] if use["target"] in seeds], found)


def _linked_users(view: View, uses: list[dict[str, Any]], found: Found) -> None:
    direct: dict[str, dict[str, Any]] = {}
    for use in sorted(uses, key=lambda row: (row["confidence"] != "resolved", row["target"])):
        direct.setdefault(use["source"], use)
    for item, use in direct.items():
        symbol = view.index.symbols[item]
        role = "test" if symbol["test"] and symbol["kind"] in _TESTS else "caller"
        _linked_item(view, role, item, use, use["target"], found)
    _dependents(view, None, set(direct), found, direct)


# Changes


def _comparable(case: Case) -> list[str]:
    names = sorted(case.heads.keys() & case.bases.keys())
    if not names:
        raise Abstain("no_base_revision")
    return names


def _one_change(
    case: Case, name: str, key: str, found: Found, quote: bool = False
) -> tuple[str | None, str | None, str]:
    """The symbol before and after, and what happened. Follows a rename only if it is unique."""
    old, new = case.pair(name)
    rows = case.workspace.changes(old, new)
    before = key if key in old.index.symbols else None
    after = key if key in new.index.symbols else None
    notes: list[str] = []
    if before and after:
        state = next((kind for kind in (*_CHANGED, "relocated") if key in rows[kind]), "unchanged")
    else:
        side, other = ("from", "to") if before else ("to", "from")
        options = [row for row in rows["rename_candidates"] if row[side] == key]
        state = "deleted" if before else "added"
        if len(options) == 1 and options[0]["unique"]:
            state, match = "renamed", options[0][other]
            before, after = before or match, after or match
        elif options:
            for row in options:
                view = new if before else old
                found.symbol_item(view, "candidate", row[other], "possible_rename", key)
            raise Abstain("ambiguous_rename", found)
    if before and after and (
        old.index.symbols[before]["path"] != new.index.symbols[after]["path"]
    ):
        notes.append("file_moved")
    if {before, after} & set(rows["interface_changed"]):
        notes.append("interface_changed")
    if before and after and before in {*rows["invalidated"], *rows["possibly_invalidated"]}:
        found.note("something_it_uses_changed", after)
    if before:
        found.symbol_item(old, "before", before, state, after, notes, quote)
    if after:
        found.symbol_item(new, "after", after, state, before, notes, quote)
    return before, after, state


def _all_changes(case: Case, name: str, found: Found) -> None:
    old, new = case.pair(name)
    rows = case.workspace.changes(old, new)
    renamed = {r["from"]: r["to"] for r in rows["rename_candidates"] if r["unique"]}
    # Two old symbols can have the same single match. Then neither rename is certain.
    twice = Counter(renamed.values())
    renamed = {a: b for a, b in renamed.items() if twice[b] == 1}
    interface = set(rows["interface_changed"])
    for kind in _CHANGED:
        for key in rows[kind]:
            symbol = (new if key in new.index.symbols else old).index.symbols[key]
            if key in renamed.values() or symbol["kind"] in ("file", "module"):
                continue  # A file differs after any edit. Its symbols say what changed.
            state = "renamed" if key in renamed else kind
            notes = ["interface_changed"] if key in interface else []
            if key in old.index.symbols:
                found.symbol_item(old, "before", key, state, renamed.get(key), notes)
            after = renamed.get(key, key)
            if after in new.index.symbols:
                found.symbol_item(new, "after", after, state, key if after != key else None, notes)
    found.note("moved_without_change", None, len(rows["relocated"]))


# Rules


def _inside(view: View, node: dict[str, Any], key: str) -> bool:
    """Whether the cited lines touch the symbol or the comment directly above it."""
    symbol, place = view.index.symbols.get(key), node["cite"]
    if not symbol or not place or symbol["path"] != place["path"]:
        return False
    first, last = symbol["span"]
    lines = view.lines(symbol["path"])
    while first > 1 and lines[first - 2].lstrip().startswith(("//", "#")):
        first -= 1
    return bool(first <= place["end"] and place["start"] <= last)


def _cite_node(view: View, node: dict[str, Any]) -> dict[str, Any]:
    place = node["cite"]
    return cite(view, place["path"], (place["start"], place["end"]), node["id"])


def _touching(view: View, graph: spec_graph.Graph, key: str) -> list[tuple[Any, set[str]]]:
    """Traces of the rules that the symbol states, implements or tests, with their places."""
    rows = []
    for trace in graph.traces():
        places = {place for _, _, nodes in trace.slots for place in nodes} | set(trace.conflicts)
        places &= graph.nodes.keys()
        if any(_inside(view, graph.nodes[item], key) for item in (trace.node, *places)):
            rows.append((trace, places))
    return rows


def _rules(case: Case, name: str, key: str, found: Found, only_broken: bool = False) -> int:
    """Rules that this symbol states, or that a place inside it implements or tests."""
    view, graph, count = case.heads[name], case.spec(name, found), 0
    if graph is None:
        return 0
    for trace, places in _touching(view, graph, key):
        rule = graph.nodes[trace.node]
        count += 1
        status, reasons = trace.status, list(trace.reasons)
        if status == "linked" and (rule["contract"], rule["about"]) in view.hidden_subjects:
            status, reasons = "unknown", ["evidence_missing"]
        for obligation, state in trace.obligations:
            if only_broken and state not in ("open", "stale"):
                continue
            found.note(f"obligation_{state}", obligation)
        if only_broken and status == "linked":
            continue
        kind = rule["value"]["type"]
        found.add(view, "rule", status, kind, trace.node, _cite_node(view, rule), key, reasons,
                  quote=True)
        for item in sorted(places):
            node = graph.nodes[item]
            state = "contradicts" if item in trace.conflicts else "same_value"
            if node["value"]["type"] == "check":
                state = "tests"
            found.add(view, "rule_place", state, node["role"] or "specification", item,
                      _cite_node(view, node), trace.node)
    return count


def _changed_rules(
    case: Case, name: str, keys: tuple[str | None, str | None] | None, found: Found
) -> None:
    old, new = case.pair(name)
    if old.spec_failed or new.spec_failed:
        found.note("specification_not_read")
    if old.spec is None or new.spec is None:
        return
    report = spec_graph.impact(old.spec, new.spec)
    edited = {row["contract"] for row in report["contracts"] if row["state"] == "edited_in_place"}
    for row in report["rules"]:
        ids = [row["rule"], *(place["node"] for place in row["places"])]
        if keys is not None and not any(
            key and item in graph.nodes and _inside(view, graph.nodes[item], key)
            for key, view, graph in ((keys[0], old, old.spec), (keys[1], new, new.spec))
            for item in ids
        ):
            continue
        side = next(
            ((view, graph.nodes[row["rule"]]) for view, graph in ((new, new.spec), (old, old.spec))
             if row["rule"] in graph.nodes and graph.nodes[row["rule"]]["cite"]), None,
        )
        if side is None:
            found.note("nothing_to_cite")
            continue
        view, node = side
        if node["contract"] in edited:
            found.note("contract_edited_in_place", node["contract"])
        status = row["status"]
        if status == "linked" and (node["contract"], node["about"]) in new.hidden_subjects:
            status = "unknown"
        found.add(view, "rule", status, node["value"]["type"], row["rule"],
                  _cite_node(view, node), None, row["causes"], quote=True)
        for item in row["obligations"]:
            if item["state"] in ("open", "stale", "gone"):
                found.note(f"obligation_{item['state']}", item["id"])
    _changed_obligations(old, new, report["obligations"], keys, found)


def _changed_obligations(
    old: View, new: View, rows: list[dict[str, Any]],
    keys: tuple[str | None, str | None] | None, found: Found,
) -> None:
    """A dropped dependency makes a duty easier to meet although no rule changed."""
    if keys is not None:
        about = {
            duty for key, view in zip(keys, (old, new), strict=True) if key and view.spec
            for trace, _ in _touching(view, view.spec, key) for duty, _ in trace.obligations
        }
        rows = [row for row in rows if row["id"] in about]
    for row in rows:
        if row["id"] in old.unsure | new.unsure:
            # The difference may only be that this caller reads less on one side.
            found.note("obligation_change_not_judged", row["id"])
            continue
        for cause in row["causes"]:
            found.note(cause if cause.startswith("obligation_") else f"obligation_{cause}", row["id"])


# Claims


def _readable(view: View) -> tuple[claim_graph.Graph, Claims] | None:
    """The claim graph without the nodes this caller may not read."""
    if view.claims is None:
        return None
    graph, places = view.claims.graph, view.claims.places
    keep = {key for key in graph.nodes if places[key].path in view.paths}
    edges = [item for item in graph.edges if {item["from"], item["to"]} <= keep]
    return claim_graph.Graph([graph.nodes[key] for key in sorted(keep)], edges), view.claims


def _named_claims(case: Case) -> tuple[str, str] | None:
    """The question may name a claim instead of a symbol."""
    names = []
    for name, view in sorted(case.heads.items()):
        readable = _readable(view)
        if readable and case.symbol in readable[0].nodes:
            if readable[0].nodes[case.symbol]["kind"] == "proposition":
                names.append(name)
    if len(names) > 1:
        raise Abstain("ambiguous_symbol")
    return (names[0], case.symbol) if names and case.symbol else None


def _claims_about(view: View, key: str) -> list[str]:
    readable = _readable(view)
    if readable is None:
        return []
    graph, claims = readable
    path = view.index.symbols[key]["path"]
    here = [
        item for item in graph.nodes
        if claims.places[item].symbol == key
        or (claims.places[item] == Place(path) and graph.nodes[item]["kind"] == "implementation")
    ]
    reached = graph.dependents(here) if here else set()
    return sorted(item for item in reached if graph.nodes[item]["kind"] == "proposition")


def _claim(
    case: Case, view: View, claim: str, found: Found, brief: bool = False,
    only_broken: bool = False,
) -> str:
    """One claim, its state, and unless ``brief`` everything that speaks for and against it."""
    readable = _readable(view)
    assert readable is not None and view.claims is not None
    graph, claims = readable
    whole = view.claims.graph
    result = assess(graph, claim, case.now, case.is_revoked, case.workspace.controller)
    state = "supported" if result.supported else (
        "contradicted" if "conflicting_evidence" in result.reasons else "insufficient"
    )
    notes = {word for word in ("stated", "observed", "reproduced") if getattr(result, word)}
    notes |= set(result.reasons)
    hidden = whole.nodes.keys() - graph.nodes.keys()
    if state == "supported" and hidden and claim in whole.dependents(hidden):
        # Support that ignores part of the record is none. Say no more than that.
        state, notes = "insufficient", notes - {"supported"} | {"evidence_missing"}
    if only_broken and state == "supported":
        return state
    if state != "supported":
        found.note(f"claim_{state}", claim)

    def add(role: str, key: str, status: str, about: str | None, words: Iterable[str]) -> None:
        node, place = graph.nodes[key], claims.places[key]
        if place.symbol is not None:
            citation = {**cite_symbol(view, place.symbol)}
        else:
            span = place.span or (1, len(view.lines(place.path)))
            citation = cite(view, place.path, span, key)
        found.add(view, role, status, node["kind"], key, citation, about, words)

    def words(key: str) -> list[str]:
        node = graph.nodes[key]
        ran = {"PASS": "run_passed", "FAIL": "run_failed"}.get(node["outcome"])
        if node["kind"] in ("observation", "reproduction") and ran is None:
            ran = "not_run"
        shown = [node["method"], node["scope"] and f"property_{node['scope']['property']}", ran]
        return [word for word in shown if word]

    def withdrawn(key: str) -> bool:
        node = graph.nodes[key]
        return case.is_revoked(node["digest"]) or case.is_revoked(node["author"])

    add("claim", claim, state, None, [*notes, *words(claim)])
    if brief:
        return state
    row = next(r for r in claim_graph.traceability(graph, case.now) if r["claim"] == claim)
    for item in row["evidence"]:
        key = item["node"]
        status = "evidence_withdrawn" if withdrawn(key) else item["why_not"]
        add("evidence", key, status, claim, words(key))
        for edge in graph.into("reproduces", key):
            add("evidence", edge["from"], "reruns", key, words(edge["from"]))
    for key in row["against"]:
        status = "evidence_withdrawn" if withdrawn(key) else "contradicts"
        add("counter_evidence", key, status, claim, words(key))
    for item in row["places"]:
        # An edge can also be outdated at its other end. The place itself is judged here.
        same = any(
            edge["to_digest"] == graph.nodes[item["node"]]["digest"]
            for edge in graph.into("depends_on", item["node"])
        )
        state_now = "current" if item["state"] == "changed" and same else item["state"]
        add("dependency", item["node"], state_now, claim, ())
    for key in result.conditions:
        add("dependency", key, "assumed", claim, ())
    for gap in row["gaps"]:
        found.note(gap, claim)
    found.limitations += result.limitations
    return state


def _code(word: str) -> str:
    return word.replace("-", "_")
