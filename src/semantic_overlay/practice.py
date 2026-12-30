"""Invented crates with a known truth, and the metadata a compiler would give for them.

The truth is written down together with the source, so the static index and the overlay can both be
compared with it. The metadata comes from the same truth. So a measurement shows how well the join uses
it, and nothing about how good a real compiler's output is.
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import Record, sha256
from repo_index import Index, MemorySource, build, selection

from .overlay import Expected, join, seal_metadata

ACTOR = {"id": "worker:synthetic-compiler", "role": "producer"}
CREATED = "2030-01-01T00:00:00Z"
REPO = "example.invalid/synthetic/core"
TOOLCHAIN = {"release": "1.99.0-synthetic", "commit": "ab" * 20}
TARGETS = {
    "hosted": {"triple": "x86_64-unknown-linux-gnu", "standard_library": "std"},
    "bare": {"triple": "x86_64-unknown-none", "standard_library": "core"},
}
_REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"


@dataclass
class Crate:
    """One package, written line by line, that remembers what each item is and uses."""

    name: str = "calc"
    folder: str = ""
    repo: str = REPO
    features: tuple[str, ...] = ()
    target: str = "hosted"
    tests: bool = True
    files: dict[str, list[str]] = field(default_factory=dict)
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    references: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[dict[str, Any]] = field(default_factory=list)
    truth: set[tuple[str, str]] = field(default_factory=set)
    """Pairs of item names: the first uses the second in this build."""

    def write(self, path: str, *lines: str) -> dict[str, Any]:
        """Append lines and return their place. The blob is filled in at the end."""
        body = self.files.setdefault(self.folder + path, [])
        first = len(body) + 1
        body += lines
        return {"path": self.folder + path, "span": [first, len(body)]}

    def item(self, name: str, kind: str, place: dict[str, Any], **more: Any) -> str:
        """An item of this build. With ``by`` it is generated, and the place is what caused it."""
        by, generator = more.pop("by", None), more.pop("generator", None)
        origin = {"type": "source", "place": place} if by is None else {
            "type": "generated", "by": by, "generator": generator, "place": place}
        self.items[name] = {
            "id": f"{self.name}:{len(self.items)}", "package": self.name, "name": name, "kind": kind,
            "origin": origin, "digest": sha256(json.dumps([name, kind, generator]).encode()),
            "public": True, "test": False, "implements": None, "foreign": None,
            "references": "complete", **more,
        }
        return name

    def use(self, source: str, name: str, *targets: str, via: str = "path", **more: Any) -> None:
        status = more.pop("status", "ambiguous" if len(targets) > 1 else "resolved")
        self.references.append({
            "source": source, "name": name, "via": via, "status": status, "targets": list(targets),
            "external": None, "place": None, **more,
        })
        self.truth |= {(source, target) for target in targets}

    def source(self, extra: dict[str, str] | None = None) -> MemorySource:
        text = {path: "\n".join(lines) + "\n" for path, lines in self.files.items()}
        return MemorySource(self.repo, text | (extra or {}))

    @property
    def expected(self) -> Expected:
        return Expected(TOOLCHAIN, TARGETS[self.target], self.tests)

    def selection(self) -> dict[str, Any]:
        cfg: dict[str, bool | str] = {"test": True} if self.tests else {}
        return selection({self.name: list(self.features)}, cfg)

    def payload(self, source: MemorySource) -> dict[str, Any]:
        blobs = {entry.path: entry.oid for entry in source.entries}

        def pinned(place: dict[str, Any] | None) -> dict[str, Any] | None:
            return place and place | {"blob": blobs[place["path"]]}

        ids = {name: item["id"] for name, item in self.items.items()}
        return {
            "schema_version": "1.0.0", "origin": "synthetic",
            "build": {
                "repository": {"id": source.repo_id, "commit": source.commit, "tree": source.tree},
                "lockfile": {"path": "Cargo.lock", "blob": blobs["Cargo.lock"]} if "Cargo.lock" in blobs else None,
                "toolchain": TOOLCHAIN, "target": TARGETS[self.target],
                "selection": self.selection(), "tests": self.tests,
            },
            "tools": [
                {"tool": tool, "status": "complete", "output": sha256(f"{tool} {source.commit}".encode())}
                for tool in ("cargo_metadata", "rustc", "rustdoc")
            ],
            "packages": [{"name": self.name, "version": "0.1.0"}],
            "items": [
                item | {"origin": item["origin"] | {"place": pinned(item["origin"]["place"])},
                        "implements": item["implements"] and ids[item["implements"]]}
                for item in self.items.values()
            ],
            "references": [
                row | {"source": ids[row["source"]], "targets": [ids[t] for t in row["targets"]],
                       "place": pinned(row["place"])}
                for row in self.references
            ],
            "dependencies": self.dependencies,
        }

    def record(self, source: MemorySource) -> Record:
        return seal_metadata(self.payload(source), actor=ACTOR, created_at=CREATED)

    def static(self, source: MemorySource) -> Index:
        return build(source, self.selection())


def crate(count: int = 1, seed: int = 5, **options: Any) -> Crate:
    """``count`` modules, each with every construct that the static index cannot decide."""
    made, draw = Crate(**options), random.Random(seed)
    fast, root = "fast" in made.features, made.name
    made.write("Cargo.toml", "[package]", f'name = "{root}"', 'version = "0.1.0"', "[features]",
               'fast = ["dep:quick"]', "[dependencies]", 'quick = { version = "1", optional = true }')
    if not made.folder:
        made.write("Cargo.lock", "version = 3", "[[package]]", 'name = "quick"', 'version = "1.2.0"',
                   f'source = "{_REGISTRY}"', 'checksum = "aa"')
    if fast:
        made.dependencies.append({
            "package": root, "name": "quick", "version": "1.2.0", "source": _REGISTRY, "features": [],
            "section": "dependencies"})
    made.write("src/lib.rs", "#![cfg_attr(not(test), no_std)]", *(f"pub mod m{n};" for n in range(count)))
    for number in range(count):
        _module(made, number, draw.randrange(count), fast)
    return made


def _module(made: Crate, number: int, other: int, fast: bool) -> None:
    path, scope = f"src/m{number}.rs", f"{made.name}::m{number}"

    def fn(name: str, *lines: str, **more: Any) -> str:
        return made.item(f"{scope}::{name}", "fn", made.write(path, *lines), **more)

    # Two types with a method of the same name, one of them outside the trait.
    trait = made.write(path, "pub trait Area {", "    fn area(&self) -> u64;", "}")
    made.item(f"{scope}::Area", "trait", trait)
    declared = made.item(f"{scope}::Area::area", "fn", {**trait, "span": [trait["span"][0] + 1] * 2})
    areas = []
    for shape in ("Square", "Line", "Ring"):
        derived = made.write(path, "#[derive(Clone)]", f"pub struct {shape}(pub u64);")
        made.item(f"{scope}::{shape}", "struct", derived)
        clone = made.item(f"{scope}::impl Clone for {shape}", "impl", derived, by="derive", generator="Clone")
        made.use(clone, "Clone", external="core::clone::Clone", status="resolved")
        head = f"impl {shape} {{" if shape == "Ring" else f"impl Area for {shape} {{"
        place = made.write(path, head, "    pub fn area(&self) -> u64 {" if shape == "Ring" else
                           "    fn area(&self) -> u64 {", "        self.0", "    }", "}")
        inside = {**place, "span": [place["span"][0] + 1, place["span"][1] - 1]}
        name = f"{scope}::Ring::area" if shape == "Ring" else f"{scope}::<{shape} as Area>::area"
        areas.append(made.item(name, "fn", inside, implements=None if shape == "Ring" else declared))
    square, line, ring = areas
    user = fn("of_square", "pub fn of_square(s: &Square) -> u64 {", "    s.area()", "}")
    made.use(user, "Square", f"{scope}::Square")
    made.use(user, "area", square, via="trait_method")
    made.truth.add((user, declared))
    user = fn("of_ring", "pub fn of_ring(s: &Ring) -> u64 {", "    s.area()", "}")
    made.use(user, "Ring", f"{scope}::Ring")
    made.use(user, "area", ring, via="method")
    user = fn("of_any", "pub fn of_any(s: &dyn Area) -> u64 {", "    s.area()", "}")
    made.use(user, "Area", f"{scope}::Area")
    made.use(user, "area", square, line, via="trait_method")
    made.truth.add((user, declared))
    # The same method name in another crate.
    user = fn("of_list", "pub fn of_list(s: &quick::List) -> u64 {", "    s.area()", "}")
    made.use(user, "area", via="method", external="quick::List::area", status="resolved")
    # A macro that makes a function.
    made.item(f"{scope}::make", "macro", made.write(
        path, "macro_rules! make {", "    ($name:ident) => {", "        pub fn $name() -> u64 { 7 }",
        "    };", "}"))
    made.item(f"{scope}::seven", "fn", made.write(path, "make!(seven);"),
              by="macro", generator=f"{scope}::make")
    made.truth.add((f"{scope}::seven", f"{scope}::make"))
    user = fn("use_seven", "pub fn use_seven() -> u64 {", f"    seven() + crate::m{other}::mode()", "}")
    made.use(user, "seven", f"{scope}::seven")
    # Alternatives by feature and by target.
    first = made.write(path, '#[cfg(feature = "fast")]', "pub fn mode() -> u64 { 1 }")
    second = made.write(path, '#[cfg(not(feature = "fast"))]', "pub fn mode() -> u64 { 2 }")
    made.item(f"{scope}::mode", "fn", first if fast else second)
    made.references.append({
        "source": user, "name": "mode", "via": "path", "status": "resolved",
        "targets": [f"{made.name}::m{other}::mode"], "external": None, "place": None})
    made.truth.add((user, f"{made.name}::m{other}::mode"))
    halt = made.write(path, '#[cfg(target_os = "none")]', "pub fn halt() {}")
    if made.target == "bare":
        made.item(f"{scope}::halt", "fn", halt)
    # A boundary to another language.
    declared_in_c = made.write(path, 'extern "C" {', f"    fn host_halt_{number}(code: u32);", "}")
    made.item(f"{scope}::host_halt_{number}", "fn", {**declared_in_c, "span": [declared_in_c["span"][0] + 1] * 2},
              foreign={"abi": "C", "symbol": f"host_halt_{number}", "direction": "import"}, public=False)
    user = fn(f"enter_{number}", "#[no_mangle]", f'pub extern "C" fn enter_{number}() {{',
              f"    unsafe {{ host_halt_{number}(0) }}", "}",
              foreign={"abi": "C", "symbol": f"enter_{number}", "direction": "export"})
    made.use(user, "host_halt", f"{scope}::host_halt_{number}")
    # Tests that only a macro writes.
    tests, inside_tests = f"tests/t{number}.rs", f"{made.name}[test t{number}]"
    body = made.write(tests, f"use {made.name}::m{number}::*;", "macro_rules! cases {",
                      "    ($($n:ident),*) => {", "        $(#[test] fn $n() { use_seven(); })*", "    };", "}")
    call = made.write(tests, "cases!(one, two);")
    if made.tests:
        made.item(f"{inside_tests}::cases", "macro", {**body, "span": [body["span"][0] + 1, body["span"][1]]},
                  test=True, references="partial")
        for name in ("one", "two"):
            made.item(f"{inside_tests}::{name}", "fn", call, by="macro", test=True,
                      generator=f"{inside_tests}::cases")
            made.use(f"{inside_tests}::{name}", "use_seven", f"{scope}::use_seven")
            made.truth.add((f"{inside_tests}::{name}", f"{inside_tests}::cases"))


def score(index: Index, made: Crate) -> dict[str, Any]:
    """Uses between items against the truth. ``sure`` counts only edges the index calls resolved."""
    names = {
        key: symbol["name"] for key, symbol in index.symbols.items()
        if symbol["active"] != "inactive" and symbol["kind"] not in (
            "file", "module", "impl", "cargo-package", "cargo-feature")
    }
    # An example body inside a macro is no item, and the truth says nothing about it.
    templates = {name for name, item in made.items.items() if item["kind"] == "macro"}
    rows = {
        (names[e["source"]], names[e["target"]], e["confidence"]) for e in index.document["edges"]
        if e["kind"] == "references" and e["source"] in names and e["target"] in names
        and names[e["source"]] not in templates
    }

    def one(found: set[tuple[str, str]]) -> dict[str, int]:
        right = len(found & made.truth)
        return {"right": right, "wrong": len(found) - right, "missed": len(made.truth) - right}

    return {
        "all": one({row[:2] for row in rows}),
        "sure": one({row[:2] for row in rows if row[2] == "resolved"}),
        "tests_found": sum(s["test"] and s["kind"] == "fn" for s in index.symbols.values()),
    }


def hide(made: Crate, every: int) -> None:
    """Metadata with holes: each nth use is one that the tools could not tell. The truth stays."""
    for number, row in enumerate(made.references):
        if every and number % every == 0:
            row.update(status="unavailable", targets=[], external=None)


def measure(
    count: int, target: str = "hosted", features: tuple[str, ...] = (), hidden: int = 0
) -> dict[str, Any]:
    made = crate(count, target=target, features=features)
    hide(made, hidden)
    source = made.source()
    start = time.perf_counter()
    static = made.static(source)
    middle = time.perf_counter()
    overlay = join(static, [made.record(source)], made.expected, source=source)
    end = time.perf_counter()
    return {
        "modules": count, "target": target, "features": list(features), "hidden_every": hidden,
        "uses": len(made.truth), "static": score(static, made), "overlay": score(overlay.index, made),
        "static_seconds": round(middle - start, 2), "join_seconds": round(end - middle, 2),
        "counts": overlay.counts, "gaps": len(overlay.gaps),
    }
