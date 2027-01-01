"""Join sanitized compiler metadata to a static index, or refuse it.

The result is an ordinary ``repo_index.Index``, so every query of #13 works on it. Nothing here runs a
compiler, and nothing is guessed: metadata for another commit, lock file, toolchain, target or feature
set is refused as a whole, and an item that cannot be placed becomes a gap.
"""

from __future__ import annotations

import dataclasses
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import (
    ContractError,
    Record,
    canonical,
    reference,
    seal,
    sha256,
    verify,
)
from repo_index import Index
from repo_index.source import Source, object_id
from repo_index.text import split_lines

KIND = "semantic_overlay.metadata"
VERSION = "semantic-overlay/1"
LIMITATIONS = (
    "The metadata is synthetic. No compiler was run.",
    "It holds for one build only. Other features, targets and toolchains can differ.",
    "A build that succeeds is no proof, no test result and no review of unsafe code.",
    "Metadata for a target does not show how that target behaves when it runs.",
    "A generated symbol cites what caused it, not lines of its own.",
)
_STD = {"std": {"std", "alloc", "core"}, "alloc": {"alloc", "core"}, "core": {"core"}}
_STANDARD = _STD["std"]


@dataclass(frozen=True)
class Expected:
    """The build that the caller asks about. Metadata does not choose it."""

    toolchain: dict[str, str]
    target: dict[str, str]
    tests: bool = True
    lockfile: tuple[str, str] | None = None  # exact path and blob in a tree with several Cargo.lock files


@dataclass
class Overlay:
    index: Index
    """The static index with the changes. Its digest differs from the static one."""
    static: Index
    build: dict[str, Any]
    packages: list[str]
    records: list[Record]
    generated: dict[str, dict[str, Any]] = field(default_factory=dict)
    refuted: list[dict[str, str]] = field(default_factory=list)
    foreign: list[dict[str, str]] = field(default_factory=list)
    dependencies: list[dict[str, Any]] = field(default_factory=list)
    gaps: set[tuple[str, str]] = field(default_factory=set)
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(
        ("joined", "generated", "added", "confirmed", "refuted", "activity_decided"), 0))
    _compiler_references: dict[tuple[str, str], set[tuple[str, str]]] = field(
        default_factory=lambda: defaultdict(set), repr=False)
    source_spans_verified: bool = False

    def citation(self, key: str) -> dict[str, Any]:
        """As ``Index.citation``. For a generated symbol the lines are the cause, and it says so."""
        return self.index.citation(key) | {"generated": self.generated.get(key)}

    def reference_evidence(self, source: str, target: str) -> dict[str, Any] | None:
        """Explain a joined reference without assigning compiler authority to a static edge."""
        def confidence(index: Index) -> str | None:
            return next((row["confidence"] for row in index.outgoing(source)
                         if row["target"] == target and row["kind"] == "references"), None)

        joined = confidence(self.index)
        if joined is None:
            return None
        return {"source": self.citation(source), "target": self.citation(target), "joined": joined,
                "static": confidence(self.static), "source_spans_verified": self.source_spans_verified, "compiler": [
                    {"record": digest, "status": status}
                    for digest, status in sorted(self._compiler_references.get((source, target), ()))
                ]}

    def seal(self, *, actor: dict[str, str], created_at: str, policy_epoch: int = 0) -> Record:
        return seal(
            kind="semantic_overlay.report", subject_id=f"overlay:{self.index.digest[7:39]}",
            purpose="evidence", actor=actor, policy_epoch=policy_epoch, created_at=created_at,
            inputs=[reference("metadata", record) for record in self.records],
            invalidated_by=["build_changed", "input_changed"],
            payload={
                "schema_version": "1.0.0", "build": self.build, "packages": self.packages,
                "static_index": self.static.digest, "joined_index": self.index.digest,
                "counts": self.counts,
                "generated": [
                    {"symbol": key, "by": row["by"], "generator": row["generator"]}
                    for key, row in sorted(self.generated.items())
                ],
                "refuted": self.refuted, "foreign": self.foreign,
                "gaps": [{"code": code, "subject": subject} for code, subject in sorted(self.gaps)],
                "limitations": list(LIMITATIONS),
            },
        )


def seal_metadata(
    payload: dict[str, Any], *, actor: dict[str, str], created_at: str, policy_epoch: int = 0
) -> Record:
    build = payload["build"]
    name = sha256(canonical([build, payload["packages"]]))[7:39]
    return seal(
        kind=KIND, subject_id=f"metadata:{name}", payload=payload, purpose="evidence", actor=actor,
        policy_epoch=policy_epoch, created_at=created_at, invalidated_by=["build_changed"],
    )


def choose(
    index: Index, records: Iterable[Record], expected: Expected, *, source: Source | None = None,
) -> tuple[Overlay | None, list[str]]:
    """The overlay, or None and why. Then the static index is what there is, with its limits."""
    try:
        return join(index, records, expected, source=source), []
    except ContractError as error:
        return None, [error.code]


def join(index: Index, records: Iterable[Record], expected: Expected, *, source: Source | None = None) -> Overlay:
    """All records describe the same build, each for packages of its own. One bad record refuses all."""
    rows = [verify(record) for record in records]
    if not rows:
        raise ContractError("no_metadata")
    repository = index.document["repository"]
    if source is not None and (source.repo_id, source.commit, source.tree) != (
        repository["id"], repository["commit"], repository["tree"],
    ):
        raise ContractError("source_mismatch")
    for record in rows:
        if record["envelope"]["kind"] != KIND:
            raise ContractError("wrong_kind")
        _check_build(index, record["payload"], expected)
    packages = [item["name"] for record in rows for item in record["payload"]["packages"]]
    if len(set(packages)) != len(packages):
        raise ContractError("duplicate_package")
    rows.sort(key=lambda row: row["envelope"]["digest"])
    return _Join(index, rows, sorted(packages), source).run()


def _check_build(index: Index, payload: dict[str, Any], expected: Expected) -> None:
    build, repository = payload["build"], index.document["repository"]
    if build["repository"]["id"] != repository["id"]:
        raise ContractError("repository_mismatch")
    if build["repository"] != repository:
        raise ContractError("stale_overlay")
    locks = {
        symbol["path"]: symbol["blob"] for symbol in index.symbols.values()
        if symbol["kind"] == "file" and symbol["path"].rsplit("/", 1)[-1] == "Cargo.lock"
    }
    lock = build["lockfile"]
    if (lock is None and locks) or (lock is not None and locks.get(lock["path"]) != lock["blob"]):
        raise ContractError("lockfile_mismatch")
    if len(locks) > 1 and expected.lockfile is None:
        raise ContractError("lockfile_selection_required")
    if expected.lockfile is not None and (lock is None or expected.lockfile != (lock["path"], lock["blob"])):
        raise ContractError("lockfile_mismatch")
    if build["selection"] != index.document["selection"]:
        raise ContractError("selection_mismatch")
    if build["toolchain"] != expected.toolchain:
        raise ContractError("toolchain_mismatch")
    if build["target"] != expected.target:
        raise ContractError("target_mismatch")
    if build["tests"] != expected.tests:
        raise ContractError("selection_mismatch", "tests")
    tools = [row["tool"] for row in payload["tools"]]
    if len(set(tools)) != len(tools) or set(tools) != {"cargo_metadata", "rustdoc", "rustc"} or any(
        row["status"] != "complete" for row in payload["tools"]
    ):
        # Half an answer looks like a whole one with things missing. The static index is better.
        raise ContractError("incomplete_metadata")


def _leaf(name: str) -> str:
    return re.split(r"::|\.", name)[-1]


class _Join:
    def __init__(self, index: Index, records: list[Record], packages: list[str], source: Source | None) -> None:
        self.static, self.records, self.packages = index, records, packages
        self.source = source
        self.line_bounds: dict[str, int] = {}
        self.repo = index.document["repository"]["id"]
        self.symbols = {key: dict(symbol) for key, symbol in index.symbols.items()}
        self.edges = {
            (e["source"], e["target"], e["kind"]): e["confidence"] for e in index.document["edges"]
        }
        self.items: dict[str, dict[str, Any]] = {}
        self.keys: dict[str, str] = {}  # item id -> symbol key
        self.blobs = {s["path"]: s["blob"] for s in index.symbols.values() if s["kind"] == "file"}
        self.manifests = {
            "/" + s["path"].removesuffix("Cargo.toml"): s["name"]
            for s in index.symbols.values() if s["kind"] == "cargo-package"
        }
        self.by_path: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for symbol in index.symbols.values():
            if symbol["kind"] not in ("file", "module"):
                self.by_path[symbol["path"]].append(symbol)
        self.result = Overlay(index, index, records[0]["payload"]["build"], packages, records,
                              source_spans_verified=source is not None)

    def run(self) -> Overlay:
        payloads = [record["payload"] for record in self.records]
        for payload in payloads:
            own = {row["name"] for row in payload["packages"]}
            for item in payload["items"]:
                if item["id"] in self.items:
                    raise ContractError("duplicate_item")
                if item["package"] not in own:
                    raise ContractError("foreign_package")
                self.items[item["id"]] = item
            self._dependencies(payload["dependencies"], own)
        # Written items first: whether a name is taken must not depend on the order of the list.
        for item in sorted(self.items.values(), key=lambda i: (i["origin"]["type"] != "source", i["id"])):
            if item["origin"]["type"] == "source":
                self._place_item(item)
            else:
                self._add_generated(item)
        self._activity()
        self._references()
        for item in self.items.values():
            if item["foreign"] and item["id"] in self.keys:
                self.result.foreign.append({
                    "symbol": self.keys[item["id"]], "abi": item["foreign"]["abi"],
                    "name": item["foreign"]["symbol"], "direction": item["foreign"]["direction"],
                })
        self.result.foreign.sort(key=lambda row: (row["symbol"], row["name"]))
        self.result.refuted.sort(key=lambda row: (row["source"], row["target"]))
        document = self.static.document | {
            # Part of the digest, so an answer from this index cannot pass for one from the static index.
            "extractor": f"{self.static.document['extractor']}+{VERSION}:" + ",".join(
                sorted(record["envelope"]["digest"] for record in self.records)),
            "symbols": [self.symbols[key] for key in sorted(self.symbols)],
            "edges": [
                {"source": s, "target": t, "kind": k, "confidence": c}
                for (s, t, k), c in sorted(self.edges.items())
            ],
            "limitations": [*self.static.document["limitations"], *LIMITATIONS],
        }
        self.result.index = dataclasses.replace(self.static, document=document)
        return self.result

    def _gap(self, code: str, subject: str) -> None:
        self.result.gaps.add((code, subject))

    # Places

    def _check_place(self, place: dict[str, Any], package: str | None = None) -> None:
        first, last = place["span"]
        if self.blobs.get(place["path"]) != place["blob"] or first > last:
            raise ContractError("source_mismatch")
        if self.source is not None:
            blob = place["blob"]
            if blob not in self.line_bounds:
                data = self.source.blob(blob)
                if object_id("blob", data) != blob:
                    raise ContractError("source_mismatch")
                try:
                    self.line_bounds[blob] = len(split_lines(data.decode("utf-8")))
                except UnicodeDecodeError:
                    raise ContractError("source_mismatch") from None
            if last > self.line_bounds[blob]:
                raise ContractError("source_mismatch")
        if package is None:
            return
        # The package of a file is that of the nearest manifest above it.
        above = [folder for folder in self.manifests if f"/{place['path']}".startswith(folder)]
        if not above or self.manifests[max(above, key=len)] != package:
            raise ContractError("foreign_package")

    def _around(self, place: dict[str, Any]) -> list[dict[str, Any]]:
        first, last = place["span"]
        return [s for s in self.by_path[place["path"]] if s["span"][0] <= first and last <= s["span"][1]]

    def _place_item(self, item: dict[str, Any]) -> None:
        place = item["origin"]["place"]
        self._check_place(place, item["package"])
        found = [
            symbol for symbol in self._around(place)
            if symbol["kind"] == item["kind"]
            and (item["kind"] == "impl" or _leaf(symbol["name"]) == _leaf(item["name"]))
        ]
        # Several on one line, such as two methods of the same name. The full name may settle it.
        exact = [symbol for symbol in found if symbol["name"] == item["name"]]
        found = exact if len(exact) == 1 else found
        if len(found) != 1:
            self._gap("not_in_static_index" if not found else "ambiguous_place", item["name"])
            return
        [symbol] = found
        if symbol["key"] in self.keys.values():
            raise ContractError("duplicate_item")
        self.keys[item["id"]] = symbol["key"]
        self.result.counts["joined"] += 1

    def _add_generated(self, item: dict[str, Any]) -> None:
        origin = item["origin"]
        if origin["place"] is None:
            raise ContractError("generated_without_origin")
        place = origin["place"]
        self._check_place(place, item["package"])
        key = f"{self.repo}#generated:{item['name']}"
        if key in self.symbols:
            raise ContractError("duplicate_item")
        if any(s["name"] == item["name"] and s["kind"] != "module" for s in self.static.symbols.values()):
            self._gap("name_is_also_written", item["name"])
        cause = {"by": origin["by"], "generator": origin["generator"], "cause": dict(place)}
        self.symbols[key] = {
            "key": key, "repo": self.repo, "kind": item["kind"], "name": item["name"],
            "path": place["path"], "blob": place["blob"], "span": list(place["span"]),
            "digest": item["digest"], "shape": None, "cfg": [], "active": "active",
            "test": item["test"], "public": item["public"], "signature": None, "external": None,
            "aliases": [],
        }
        self.keys[item["id"]] = key
        self.result.generated[key] = cause
        self.result.counts["generated"] += 1
        self._edge(f"{self.repo}#file:{place['path']}", key, "contains", "resolved")
        if origin["by"] == "macro" and origin["generator"]:
            # A changed macro changes what it makes.
            macros = [
                symbol["key"] for symbol in self.static.symbols.values()
                if symbol["kind"] == "macro" and symbol["name"] == origin["generator"]
            ]
            for macro in macros:
                self._edge(key, macro, "references", "resolved" if len(macros) == 1 else "ambiguous")
            if not macros:
                self._gap("generator_not_in_index", origin["generator"])

    def _edge(self, source: str, target: str, kind: str, confidence: str) -> None:
        if source == target:
            return
        old = self.edges.get((source, target, kind))
        self.result.counts["added" if old is None else "confirmed"] += 1
        if old != "resolved":
            self.edges[source, target, kind] = confidence

    # Meaning

    def _activity(self) -> None:
        """What was compiled is active. What was not is inactive only where a condition explains it."""
        seen = set(self.keys.values())
        files = {self.symbols[key]["path"] for key in seen}
        tests = self.result.build["tests"]
        for key, symbol in self.symbols.items():
            if key in seen:
                if symbol["active"] == "inactive":
                    self._gap("compiled_but_called_inactive", key)
                self.result.counts["activity_decided"] += symbol["active"] != "active"
                symbol["active"] = "active"
            elif symbol["path"] in files and symbol["kind"] in ("fn", "struct", "enum", "trait", "const"):
                if symbol["test"] and not tests:
                    continue
                if symbol["active"] == "unknown" and symbol["cfg"]:
                    symbol["active"] = "inactive"
                    self.result.counts["activity_decided"] += 1
                elif symbol["active"] == "active":
                    self._gap("not_seen_by_compiler", key)

    def _reference_rows(self):
        for record in self.records:
            payload = record["payload"]
            owners = {row["name"] for row in payload["packages"]}
            for row in payload["references"]:
                owner = self.items.get(row["source"])
                if owner is None or not set(row["targets"]) <= self.items.keys():
                    raise ContractError("dangling_item")
                if owner["package"] not in owners:
                    raise ContractError("foreign_package")
                if row["place"] is not None:
                    self._check_reference_place(row["place"], owner)
                yield row, record["envelope"]["digest"]

    def _check_reference_place(self, place: dict[str, Any], owner: dict[str, Any]) -> None:
        self._check_place(place)
        origin = owner["origin"]["place"]
        if (place["path"], place["blob"]) != (origin["path"], origin["blob"]):
            raise ContractError("source_mismatch")
        key = self.keys.get(owner["id"])
        if key is not None:
            first, last = self.symbols[key]["span"]  # for generated items, this is the cause
            if not first <= place["span"][0] <= place["span"][1] <= last:
                raise ContractError("source_mismatch")

    def _references(self) -> None:
        standard = _STD[self.result.build["target"]["standard_library"]]
        told: dict[str, set[str]] = defaultdict(set)
        unknown: dict[str, set[str]] = defaultdict(set)  # source -> method names, or "" for any
        for row, digest in self._reference_rows():
            root = (row["external"] or "").split("::")[0]
            if root in _STANDARD - standard:
                raise ContractError("standard_library_conflict")
            targets = row["targets"]
            fine = {
                "resolved": len(targets) + (row["external"] is not None) == 1,
                "ambiguous": len(targets) > 1 and row["external"] is None,
                "unavailable": not targets and row["external"] is None,
            }[row["status"]]
            if not fine:
                raise ContractError("contradictory_reference")
            source = self.keys.get(row["source"])
            if source is None:
                continue
            # A path can be renamed by an import, so not knowing it leaves every guess open.
            name = _leaf(row["name"]) if row["via"] in ("method", "trait_method") else ""
            if row["status"] == "unavailable":
                unknown[source].add(name)
                self._gap("reference_not_resolved", source)
                continue
            for target in targets:
                if target not in self.keys:
                    unknown[source].add("")
                    continue
                joined = self.keys[target]
                self._edge(source, joined, "references", row["status"])
                self.result._compiler_references[source, joined].add((digest, row["status"]))
                told[source].add(joined)
                # A caller of an implementation also rests on what the trait declares.
                declared = self.items[target]["implements"]
                if declared is not None:
                    if declared not in self.items:
                        raise ContractError("dangling_item")
                    if declared in self.keys:
                        self._edge(source, self.keys[declared], "references", "resolved")
                        told[source].add(self.keys[declared])
        self._refute(told, unknown)

    def _refute(self, told: dict[str, set[str]], unknown: dict[str, set[str]]) -> None:
        """Drop guesses by name where the compiler listed every use, and this was not one."""
        complete = {
            self.keys[item["id"]] for item in self.items.values()
            if item["references"] == "complete" and item["id"] in self.keys
        }
        known = set(self.keys.values())
        for (source, target, kind), confidence in sorted(self.edges.items()):
            if kind != "references" or confidence == "resolved" or source not in complete:
                continue
            open_names = unknown[source] & {"", _leaf(self.symbols[target]["name"])}
            # A target the compiler did not name is only ruled out if this build left it out.
            settled = target in known or self.symbols[target]["active"] == "inactive"
            if open_names or target in told[source] or not settled:
                continue
            del self.edges[source, target, kind]
            self.result.refuted.append({"source": source, "target": target, "confidence": confidence})
        self.result.counts["refuted"] = len(self.result.refuted)

    def _dependencies(self, rows: list[dict[str, Any]], owners: set[str]) -> None:
        """Every crate that was built has to be the one that the lock file names."""
        lock = self.result.build["lockfile"]
        locked = {
            (row["name"], row["version"], row["source"])
            for row in self.static.document["dependencies"]
            if lock and row["system"] == "cargo-lock" and row["path"] == lock["path"]
        }
        for row in rows:
            if row["package"] not in owners:
                raise ContractError("dependency_conflict")
            if (row["name"], row["version"], row["source"]) not in locked:
                raise ContractError("dependency_conflict")
        self.result.dependencies.extend(rows)
        built = {(row["package"], row["name"]) for row in self.result.dependencies}
        for row in self.static.document["dependencies"]:
            if row["system"] == "cargo" and row["owner"] in owners and (
                row["owner"], row["name"]
            ) not in built:
                self._gap("dependency_not_in_this_build", f"{row['owner']}:{row['name']}")
