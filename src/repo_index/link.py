"""Link per-file facts into symbols and edges.

Linking is a pure function of (tree entries, facts, selection). It never sees
whether facts were freshly extracted or reused, which is why an incremental
refresh and a clean rebuild cannot differ in logical output.

Edge confidence: `resolved` (one target by scope rules), `ambiguous` (several
candidates, all recorded) and `name-only` (a method matched by name).
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from urllib.parse import unquote

from fzkml_common import canonical, sha256

from .cfg import combine
from .rust import Declaration, Target

RESOLVED, AMBIGUOUS, NAME_ONLY = "resolved", "ambiguous", "name-only"
MAX_PATH = 16  # mutually recursive imports could otherwise grow without end


def digest(value) -> str:
    return sha256(canonical(value))


_EXTERNAL_ROOTS = {"std", "core", "alloc"}


class Linker:
    def __init__(self, repo_id: str, entries, facts: dict[str, dict], selection: dict):
        self.repo = repo_id
        self.entries = {e.path: e for e in entries}
        self.facts = {p: f for p, f in facts.items() if f["data"] is not None}
        self.selected = {row["package"]: row["features"] for row in selection["features"]}
        self.flags = {row["flag"]: row["value"] for row in selection["cfg"]}
        self.symbols: dict[str, dict] = {}
        self.edges: set[tuple[str, str, str, str]] = set()
        self.dependencies: list[dict] = []
        self.names: dict[str, frozenset[str]] = {}
        self.crates: dict[tuple[str, str], list[dict]] = {}
        self.libraries: dict[str, str] = {}
        self.unresolved = 0
        self.memo: dict[tuple, frozenset[str]] = {}
        self.py_memo: dict[tuple, frozenset[str]] = {}
        self.by_method: dict[str, set[str]] = defaultdict(set)
        self.rust_declarations: dict[str, Declaration] = {}
        self.rust_targets: dict[tuple[str, str], Target] = {}

    def run(self):
        for path, entry in self.entries.items():
            self.symbol("file", path, path, entry.oid, [1, 1], "git:" + entry.oid)
        self.packages()
        self.rust_modules()
        self.python_modules()
        self.bindings()
        self.documents()
        self.rust_edges()
        self.python_edges()
        self.document_edges()
        return self

    # -- records ---------------------------------------------------------

    def key(self, kind: str, name: str) -> str:
        return f"{self.repo}#{kind}:{name}"

    def symbol(self, kind, name, path, blob, span, content, **more) -> str:
        space = kind if kind in ("file", "module", "impl", "package", "feature") else "item"
        space = more.pop("space", space)
        key, cfg = self.key(space, name), more.get("cfg") or []
        if key in self.symbols:  # cfg alternatives, macro and value namespaces
            key += "~" + digest([kind, cfg])[7:15]
            serial, base = 1, key
            while key in self.symbols:
                serial += 1
                key = f"{base}.{serial}"
        self.symbols[key] = {
            "key": key,
            "repo": self.repo,
            "kind": kind,
            "name": name,
            "path": path,
            "blob": blob,
            "span": list(span),
            "digest": content,
            "shape": more.get("shape"),
            "cfg": cfg,
            "active": more.get("active", "active"),
            "test": more.get("test", False),
            "public": more.get("public", False),
            "signature": more.get("signature"),
            "external": None,
            "aliases": [],
        }
        return key

    def outside(self, key: str, names: set[str]):
        """Bind the names an item takes from outside the repository. No edge can show those."""
        if names:
            self.symbols[key]["external"] = digest(sorted(names))
            self.names[key] = frozenset(names)

    def edge(self, source: str, target: str, kind: str, confidence: str = RESOLVED):
        if source != target and source in self.symbols and target in self.symbols:
            self.edges.add((source, target, kind, confidence))

    def many(self, source: str, targets, kind: str):
        targets = set(targets) - {source}
        for target in targets:
            self.edge(source, target, kind, RESOLVED if len(targets) == 1 else AMBIGUOUS)

    def file(self, path: str) -> str:
        return self.key("file", path)

    def mention(self, source: str, candidates, base: str = "", kind: str = "mentions"):
        for raw in candidates:
            for candidate in {posixpath.normpath(raw), posixpath.normpath(f"{base}/{raw}")}:
                candidate = candidate.lstrip("/")
                if candidate in self.entries:
                    self.edge(source, self.file(candidate), kind)

    # -- packages and features ------------------------------------------

    def packages(self):
        self.cargo: dict[str, dict] = {}  # directory -> manifest facts
        workspaces = {}
        for path, fact in sorted(self.facts.items()):
            data, blob = fact["data"], self.entries[path].oid
            lines = [1, 1]
            if fact["class"] == "cargo-manifest":
                directory = posixpath.dirname(path)
                if data["workspace_dependencies"] or data["members"]:
                    workspaces[directory] = {d["alias"]: d for d in data["workspace_dependencies"]}
                if data["package"]:
                    self.cargo[directory] = data | {"path": path}
                    self.symbol(
                        "cargo-package",
                        data["package"],
                        path,
                        blob,
                        lines,
                        digest(data),
                        space="package",
                    )
                    for name, implied in data["features"].items():
                        self.symbol(
                            "cargo-feature",
                            f"{data['package']}/{name}",
                            path,
                            blob,
                            lines,
                            digest([name, implied]),
                            space="feature",
                        )
            elif fact["class"] in ("python-manifest", "python-requirements"):
                for row in data["dependencies"]:
                    self.dependencies.append(
                        self.dep("pypi", path, None, row["name"], row["version"], row["section"])
                    )
            elif fact["class"] == "lockfile":
                system = "cargo-lock" if path.endswith("Cargo.lock") else "pypi-lock"
                for row in data["packages"]:
                    self.dependencies.append(
                        self.dep(
                            system,
                            path,
                            None,
                            row["name"],
                            row["version"],
                            "locked",
                            source=row["source"],
                            checksum=row["checksum"],
                        )
                    )
        names = {d["package"]: directory for directory, d in self.cargo.items()}
        self.lib_ident: dict[str, str] = {}
        for directory, data in self.cargo.items():
            lib = next((t for t in data["targets"] if t["kind"] == "lib"), {})
            self.lib_ident[directory] = lib.get("name") or data["package"].replace("-", "_")
            self.libraries[data["package"]] = self.lib_ident[directory]
        self.links: dict[str, dict[str, str]] = {}
        for directory, data in self.cargo.items():
            package, local = self.key("package", data["package"]), {}
            for row in data["dependencies"]:
                if row["workspace"]:
                    root = next(
                        (workspaces[r] for r in self.parents(directory) if r in workspaces), {}
                    )
                    shared = root.get(row["alias"], {})
                    row = row | {
                        k: shared.get(k) for k in ("name", "version", "git", "rev") if shared.get(k)
                    }
                    if shared.get("path"):
                        origin = next(r for r in self.parents(directory) if r in workspaces)
                        row["path"] = posixpath.relpath(
                            posixpath.join(origin or ".", shared["path"]), directory or "."
                        )
                declared = self.dep(
                    "cargo",
                    data["path"],
                    data["package"],
                    row["name"],
                    row["version"],
                    row["section"],
                    source=row["git"],
                    rev=row["rev"],
                    features=row["features"],
                    target=row["target"],
                    optional=row["optional"],
                )
                self.dependencies.append(declared)
                alias = (data["package"], row["alias"])
                self.crates.setdefault(alias, []).append(declared)
                if row["path"]:
                    place = posixpath.normpath(posixpath.join(directory, row["path"]))
                    place = "" if place == "." else place
                    if place in self.cargo:
                        self.edge(
                            package, self.key("package", self.cargo[place]["package"]), "depends-on"
                        )
                        ident = (
                            row["alias"].replace("-", "_")
                            if row["alias"] != row["name"]
                            else self.lib_ident[place]
                        )
                        local[ident] = place
            self.links[directory] = local
        self.features = self.resolve_features(names)

    @staticmethod
    def parents(directory: str):
        while True:
            yield directory
            if not directory:
                return
            directory = posixpath.dirname(directory)

    def dep(self, system, path, owner, name, version, section, **more) -> dict:
        row = {
            "system": system,
            "path": path,
            "owner": owner,
            "name": name,
            "version": version,
            "section": section,
            "source": None,
            "checksum": None,
            "rev": None,
            "features": [],
            "target": None,
            "optional": False,
        }
        return row | more

    def resolve_features(self, names: dict[str, str]) -> dict[str, frozenset[str]]:
        """Fixed point of the declared selection over in-repository packages."""
        chosen: dict[str, set[str]] = {}
        for directory, data in self.cargo.items():
            wanted = self.selected.get(data["package"], ["default"])
            chosen[directory] = set(wanted)
        changed = True
        while changed:
            before = {k: set(v) for k, v in chosen.items()}
            for directory, data in self.cargo.items():
                for name in sorted(chosen[directory]):
                    for item in data["features"].get(name, []):
                        head, _, tail = item.replace("?/", "/").partition("/")
                        if tail:
                            place = self.links[directory].get(head.replace("-", "_"))
                            if place is not None:
                                chosen[place].add(tail)
                        else:
                            chosen[directory].add(head.removeprefix("dep:"))
                for row in data["dependencies"]:
                    place = names.get(row["name"])
                    if row["path"] and place is not None and row["section"] == "dependencies":
                        chosen[place].update(row["features"])
            changed = chosen != before
        return {k: frozenset(v) for k, v in chosen.items()}

    # -- Rust ------------------------------------------------------------

    def rust_modules(self):
        """Assign files to crate modules by following `mod` declarations."""
        self.modules: dict[tuple[str, str], dict] = {}  # (crate, module path) -> scope
        reached: set[str] = set()
        rust = {p for p, f in self.facts.items() if f["class"] == "rust"}
        for directory, data in sorted(self.cargo.items()):
            for crate, root, kind in self.targets(directory, data, rust):
                self.load_module(crate, directory, "", root, [], reached, kind, root)
        for path in sorted(rust - reached):  # not reachable from a declared target
            self.load_module(f"[file {path}]", None, "", path, [], reached, "orphan", path)

    def targets(self, directory, data, rust):
        def at(name):
            return posixpath.normpath(posixpath.join(directory, name))

        package, seen = data["package"], set()
        declared = [t for t in data["targets"] if t["path"]]
        rows = [(t["kind"], t["name"] or package, at(t["path"])) for t in declared]
        named = {t["kind"] for t in data["targets"] if t["kind"] == "lib" and t["path"]}
        if "lib" not in named:
            rows.append(("lib", None, at("src/lib.rs")))
        rows.append(("bin", package, at("src/main.rs")))
        rows.append(("build", "build", at("build.rs")))
        for kind, folder in (
            ("bin", "src/bin"),
            ("test", "tests"),
            ("example", "examples"),
            ("bench", "benches"),
        ):
            base = at(folder) + "/"
            for path in sorted(p for p in rust if p.startswith(base)):
                rest = path[len(base) :]
                if "/" not in rest:
                    rows.append((kind, rest[:-3], path))
                elif rest.count("/") == 1 and rest.endswith("/main.rs"):
                    rows.append((kind, rest.split("/")[0], path))
        for kind, name, path in rows:
            if path in rust and (kind, path) not in seen and path not in {p for _, p in seen}:
                seen.add((kind, path))
                crate = self.lib_ident[directory] if kind == "lib" else f"{package}[{kind} {name}]"
                yield crate, path, kind

    def load_module(self, crate, directory, module, path, cfg, reached, kind, root,
                    visibility="crate_root", parents=()):
        if (crate, module) in self.modules or self.facts.get(path, {}).get("class") != "rust":
            return
        first = path not in reached
        reached.add(path)
        facts, blob = self.facts[path]["data"], self.entries[path].oid
        features = self.features.get(directory, frozenset())
        flags = self.flags
        in_test = kind == "test"
        if (crate, root) not in self.rust_targets:
            self.rust_targets[crate, root] = Target(
                crate, kind, root, self.entries[root].oid,
                tuple(sorted(features)), facts["no_std"],
            )
        target = self.rust_targets[crate, root]

        def scope_of(parts):
            return "::".join(filter(None, [module, *parts]))

        def visibility_of(name):
            while (crate, name) not in self.modules:
                name = name.rpartition("::")[0]
            return self.modules[crate, name]["visibility_path"]

        def new_scope(name, key, test, visibility_path):
            self.modules[(crate, name)] = {
                "key": key,
                "names": defaultdict(list),
                "uses": defaultdict(list),
                "globs": [],
                "directory": directory,
                "test": test,
                "visibility_path": visibility_path,
            }

        qualified = f"{crate}::{module}" if module else crate
        body = digest(
            [
                [[i["kind"], i["name"], i["scope"]] for i in facts["items"]],
                facts["uses"],
                [{k: v for k, v in mod.items() if k != "visibility"} for mod in facts["mods"]],
            ]
        )
        key = self.symbol(
            "module",
            qualified,
            path,
            blob,
            [1, 1],
            body,
            cfg=cfg,
            active=combine(cfg, features, flags),
            test=in_test,
        )
        new_scope(module, key, in_test, (*parents, (qualified, visibility)))
        self.rust_declarations[key] = Declaration(target, visibility, parents)
        self.edge(self.file(path), key, "contains")
        rows = []
        for item in facts["items"]:
            inside = scope_of(item["scope"])
            name = f"{crate}::{inside}::{item['name']}" if inside else f"{crate}::{item['name']}"
            predicates = cfg + item["cfg"]
            attrs = {a.split("(")[0] for a in item["attrs"]}
            test = (
                in_test or "test" in predicates or bool(attrs & {"test", "tokio::test", "proptest"})
            )
            item_key = self.symbol(
                item["kind"],
                name,
                path,
                blob,
                item["span"],
                item["digest"],
                shape=item["shape"],
                cfg=predicates,
                test=test,
                active=combine(predicates, features, flags),
                public=item["exported"] and not test,
                signature=item["signature"],
                space={"mod": "module", "impl": "impl"}.get(item["kind"], "item"),
            )
            rows.append((item, item_key, inside))
            visibility_path = visibility_of(inside)
            self.rust_declarations[item_key] = Declaration(target, item["visibility"], visibility_path)
            owner = item["owner"] or {}
            if item["kind"] == "mod":
                new_scope(scope_of([*item["scope"], item["name"]]), item_key, test,
                          (*visibility_path, (name, item["visibility"])))
            elif item["kind"] == "fn" and owner:
                self.by_method[item["name"]].add(item_key)
            for name_ in re.findall(r'feature="([^"]+)"', " ".join(predicates)):
                package = self.cargo.get(directory, {}).get("package")
                self.edge(item_key, self.key("feature", f"{package}/{name_}"), "gated-by")
        for item, item_key, inside in rows:
            parent = self.modules.get((crate, inside))
            if parent:  # direct module members; methods are reached through types
                self.edge(parent["key"], item_key, "contains")
                if item["kind"] not in ("impl",):
                    parent["names"][item["name"]].append(item_key)
        for use in facts["uses"]:
            scope = self.modules.get((crate, scope_of(use["scope"])))
            if scope:
                if use["path"][-1] == "*":
                    scope["globs"].append(use["path"][:-1])
                elif use["alias"] != "_":
                    scope["uses"][use["alias"]].append(use["path"])
        self.rust_rows = getattr(self, "rust_rows", [])
        self.rust_rows += [
            (crate, module, path, first, item, k, inside) for item, k, inside in rows
        ]
        folder = posixpath.dirname(path)
        if path != root and posixpath.basename(path) != "mod.rs":
            folder = path[:-3]
        for mod in facts["mods"]:
            base = posixpath.join(folder, *mod["scope"])
            options = [f"{base}/{mod['name']}.rs", f"{base}/{mod['name']}/mod.rs"]
            if mod["path"]:
                options = [posixpath.join(posixpath.dirname(path), mod["path"])]
            for option in map(posixpath.normpath, options):
                if option in self.facts:
                    child = scope_of([*mod["scope"], mod["name"]])
                    parent = visibility_of(scope_of(mod["scope"]))
                    self.load_module(
                        crate, directory, child, option, cfg + mod["cfg"], reached, kind, root,
                        mod["visibility"], parent,
                    )
                    break

    def rust_lookup(self, crate, module, parts, owner=None, seen=None) -> set[str]:
        """Symbols a path may denote. Empty means external or local.

        `seen` is shared by one whole query, so cyclic globs and re-exports are
        visited once. Only complete queries are memoised, never partial ones.
        """
        state = (crate, module, tuple(parts), (owner or {}).get("type"))
        if seen is None:
            if state not in self.memo:
                self.memo[state] = frozenset(self._rust_lookup(crate, module, parts, owner, set()))
            return set(self.memo[state])
        if state in seen:
            return set()
        return self._rust_lookup(crate, module, parts, owner, seen)

    def _rust_lookup(self, crate, module, parts, owner, seen) -> set[str]:
        seen.add((crate, module, tuple(parts), (owner or {}).get("type")))
        head, rest = parts[0], list(parts[1:])
        if head == "crate":
            return self.rust_walk(crate, "", rest, seen)
        if head == "self":
            return self.rust_walk(crate, module, rest, seen)
        if head == "super":
            return self.rust_walk(crate, module.rpartition("::")[0], rest, seen)
        if head == "Self" and owner and owner.get("type"):
            return self.rust_lookup(crate, module, [*owner["type"].split("::"), *rest], None, seen)
        scope = self.modules.get((crate, module))
        if scope and (
            head in scope["names"]
            or head in scope["uses"]
            or (crate, "::".join(filter(None, [module, head]))) in self.modules
        ):
            return self.rust_walk(crate, module, list(parts), seen)
        place = self.links.get(scope["directory"], {}).get(head) if scope else None
        if place is None and scope and scope["directory"] is not None:
            if head == self.lib_ident.get(scope["directory"]):
                place = scope["directory"]
        if place is not None:
            return self.rust_walk(self.lib_ident[place], "", rest, seen)
        return self.rust_globs(crate, module, parts, seen) if scope else set()

    def rust_globs(self, crate, module, parts, seen) -> set[str]:
        """Expand only globs whose first segment resolves without another glob."""
        scope, found = self.modules[(crate, module)], set()
        for glob in scope["globs"]:
            head = glob[0]
            direct = (
                head in ("crate", "self", "super")
                or head in scope["names"]
                or head in scope["uses"]
                or head in self.links.get(scope["directory"], {})
                or head == self.lib_ident.get(scope["directory"])
                or (crate, "::".join(filter(None, [module, head]))) in self.modules
            )
            if direct and len(glob) + len(parts) <= MAX_PATH:
                found |= self.rust_lookup(crate, module, [*glob, *parts], None, seen)
        return found

    def rust_walk(self, crate, module, parts, seen) -> set[str]:
        scope = self.modules.get((crate, module))
        if scope is None:
            return set()
        if not parts:
            return {scope["key"]}
        head, rest = parts[0], parts[1:]
        child = "::".join(filter(None, [module, head]))
        found: set[str] = set()
        if (crate, child) in self.modules:
            found |= self.rust_walk(crate, child, rest, seen)
        for key in scope["names"].get(head, ()):
            if not rest:
                if self.symbols[key]["kind"] != "mod":
                    found.add(key)
                continue
            if self.symbols[key]["kind"] == "mod":
                continue
            found |= self.type_members.get((self.symbols[key]["name"], rest[0]), {key})
        for path in scope["uses"].get(head, ()):
            if path[0] == head:  # `use dep::dep`: the first segment is the crate itself
                place = self.links.get(scope["directory"], {}).get(head)
                if place is not None:
                    found |= self.rust_walk(self.lib_ident[place], "", [*path[1:], *rest], seen)
            elif len(path) + len(rest) <= MAX_PATH:
                found |= self.rust_lookup(crate, module, [*path, *rest], None, seen)
        return found or self.rust_globs(crate, module, parts, seen)

    def rust_external(self, crate, module, parts) -> set[str]:
        """Full paths outside the repository that a path may denote."""
        state = (crate, module, tuple(parts))
        if state not in self.external_memo:
            self.external_memo[state] = frozenset(self._external(crate, module, parts, set()))
        return set(self.external_memo[state])

    def _external(self, crate, module, parts, seen) -> set[str]:
        state = (crate, module, tuple(parts))
        scope = self.modules.get((crate, module))
        if state in seen or not parts or scope is None:
            return set()
        if len(parts) > MAX_PATH:
            return {"::".join(parts)}
        seen.add(state)
        head, rest = parts[0], list(parts[1:])
        if head in ("crate", "self", "super"):
            home = {"crate": "", "self": module, "super": module.rpartition("::")[0]}[head]
            return self._external(crate, home, rest, seen)
        if (crate, "::".join(filter(None, [module, head]))) in self.modules:
            child = "::".join(filter(None, [module, head]))
            return self._external(crate, child, rest, seen)
        place = self.links.get(scope["directory"], {}).get(head)
        if head in scope["uses"]:
            found: set[str] = set()
            for path in scope["uses"][head]:
                if path[0] != head:
                    found |= self._external(crate, module, [*path, *rest], seen)
                elif place is not None:
                    found |= self._external(self.lib_ident[place], "", [*path[1:], *rest], seen)
                else:
                    found.add("::".join([*path, *rest]))
            return found
        if head in scope["names"]:
            return set()
        if place is not None:
            return self._external(self.lib_ident[place], "", rest, seen)
        found = {"::".join(parts)}
        for glob in scope["globs"]:  # The name may come from any of them.
            if glob[0] != head:
                found |= self._external(crate, module, [*glob, *parts], seen)
        return found

    def rust_edges(self):
        self.external_memo: dict[tuple, frozenset[str]] = {}
        self.type_members: dict[tuple[str, str], set[str]] = {}
        self.memo.clear()  # results before type members exist are weaker
        rows = getattr(self, "rust_rows", [])
        pending = []
        for crate, module, _, _, item, key, inside in rows:
            owner = item["owner"]
            if not owner:
                continue
            # An impl or trait is one scope below the module that holds it.
            home = inside if item["kind"] == "impl" else inside.rpartition("::")[0]
            if "type" in owner and owner["impl_trait"] and item["kind"] != "impl":
                home = self.home(crate, module, item)
            pending.append((crate, home, item, key, owner))
        for crate, home, item, key, owner in pending:
            name = owner.get("type") or owner.get("trait")
            for target in self.rust_lookup(crate, home, name.split("::")):
                if item["kind"] != "impl":
                    member = (self.symbols[target]["name"], item["name"])
                    self.type_members.setdefault(member, set()).add(key)
        self.memo.clear()
        for crate, module, _, _, item, key, _ in rows:
            home = self.home(crate, module, item)
            owner = item["owner"]
            if item["kind"] == "impl":
                self.many(
                    key, self.rust_lookup(crate, home, owner["type"].split("::")), "implements-for"
                )
                if owner["impl_trait"]:
                    self.many(
                        key,
                        self.rust_lookup(crate, home, owner["impl_trait"].split("::")),
                        "implements",
                    )
            outside: set[str] = set()
            for path in {owner[k] for k in ("type", "impl_trait") if (owner or {}).get(k)}:
                outside |= self.rust_external(crate, home, path.split("::"))
            for path in item["paths"]:
                targets = self.rust_lookup(crate, home, path.split("::"), owner)
                outside |= self.rust_external(crate, home, path.split("::"))
                if targets:
                    self.many(key, targets, "references")
                    if self.symbols[key]["test"] and path in item["asserts"]:
                        self.many(key, targets, "asserts")
                elif "::" in path and path.split("::")[0] not in _EXTERNAL_ROOTS:
                    self.unresolved += 1
            self.outside(key, outside)
            for name in item["methods"]:
                for target in self.by_method.get(name, ()):
                    self.edge(key, target, "references", NAME_ONLY)
            self.mention(key, item["strings"], posixpath.dirname(self.symbols[key]["path"]))
        for (crate, module), scope in self.modules.items():
            for alias, paths in scope["uses"].items():
                for path in paths:
                    for target in self.rust_lookup(crate, module, path):
                        name = "::".join(filter(None, [crate, module, alias]))
                        if self.symbols[target]["name"] != name:
                            self.symbols[target]["aliases"].append(name)
                        self.edge(scope["key"], target, "imports")

    def home(self, crate, module, item) -> str:
        """The innermost real module around an item (skipping types and traits)."""
        parts = item["scope"]
        for size in range(len(parts), -1, -1):
            name = "::".join(filter(None, [module, *parts[:size]]))
            if (crate, name) in self.modules:
                return name
        return module

    # -- Python ----------------------------------------------------------

    def python_modules(self):
        self.py: dict[str, list[str]] = defaultdict(list)  # dotted name -> file paths
        self.py_scope: dict[str, dict] = {}
        paths = sorted(p for p, f in self.facts.items() if f["class"] == "python")
        for path in paths:
            stem = path[:-3] if path.endswith(".py") else path
            parts = stem.split("/")
            if parts[-1] == "__init__":
                parts.pop()
            folder, depth = posixpath.dirname(path), 0
            while folder and f"{folder}/__init__.py" in self.entries:
                folder, depth = posixpath.dirname(folder), depth + 1
            size = depth + (0 if path.endswith("/__init__.py") else 1)
            short, full = ".".join(parts[-size:] if size else parts), ".".join(parts)
            for name in {short, full}:
                self.py[name].append(path)
            fact, blob = self.facts[path]["data"], self.entries[path].oid
            test = bool(re.search(r"(^|/)(tests?/|test_|conftest)", path))
            module = fact["module"]
            key = self.symbol(
                "module",
                f"py {full}",
                path,
                blob,
                [1, module["lines"]],
                module["digest"],
                test=test,
            )
            if short != full:
                self.symbols[key]["aliases"].append(short)
            self.edge(self.file(path), key, "contains")
            scope = self.py_scope[path] = {
                "key": key,
                "name": full,
                "short": short,
                "names": defaultdict(list),
                "members": defaultdict(list),
                "rows": [],
                "package": path.endswith("__init__.py"),
            }
            for item in fact["items"]:
                name = ".".join([full, *item["scope"], item["name"]])
                item_key = self.symbol(
                    item["kind"],
                    name,
                    path,
                    blob,
                    item["span"],
                    item["digest"],
                    shape=item["shape"],
                    test=test and item["name"].lower().startswith("test"),
                    public=item["public"] and not test,
                    signature=item["signature"],
                )
                scope["rows"].append((item, item_key))
                owner = ".".join(item["scope"])
                if owner:
                    scope["members"][(owner, item["name"])].append(item_key)
                    self.by_method[item["name"]].add(item_key)
                else:
                    scope["names"][item["name"]].append(item_key)
                    self.edge(key, item_key, "contains")

    def bindings(self):
        """Python names that a compiled Rust extension exposes."""
        self.type_members = {}
        self.bound: dict[str, dict[str, set[str]]] = {}
        modules = {}
        for path, fact in self.facts.items():
            if fact["class"] == "python-manifest" and fact["data"]["maturin"]:
                row = fact["data"]["maturin"]
                place = posixpath.normpath(
                    posixpath.join(posixpath.dirname(path), posixpath.dirname(row["manifest"]))
                )
                modules["" if place == "." else place] = (row["module"], path)
        for crate, module, _, _, item, key, _ in getattr(self, "rust_rows", []):
            if not any(re.match(r"pymodule\b", a) for a in item["attrs"]):
                continue
            home = self.home(crate, module, item)
            directory = self.modules[(crate, home)]["directory"]
            declared, manifest = modules.get(directory, (None, None))
            name = declared or self.python_name(item)
            members: dict[str, set[str]] = defaultdict(set)
            rows = [("module", "", {key})]
            for export in item["exports"]:
                if export[0] == "value":
                    targets = (
                        self.rust_lookup(crate, home, export[2].split("::"))
                        if len(export) > 2
                        else set()
                    )
                    rows.append(("value", export[1], targets | {key}))
                    continue
                for target in self.rust_lookup(crate, home, export[1].split("::")):
                    rows.append(
                        (export[0], self.exposed.get(target, export[1].split("::")[-1]), {target})
                    )
            for kind, member, targets in rows:
                full = f"{name}.{member}" if member else name
                first = self.symbols[sorted(targets)[0]]
                content = digest([kind, full, sorted(self.symbols[t]["digest"] for t in targets)])
                bound = self.symbol(
                    f"py-binding-{kind}",
                    full,
                    first["path"],
                    first["blob"],
                    first["span"],
                    content,
                    space="binding",
                )
                for target in targets:
                    self.edge(bound, target, "binds")
                if manifest:
                    self.edge(bound, self.file(manifest), "configured-by")
                if member:
                    members[member].add(bound)
                    self.edge(self.key("binding", name), bound, "contains")
            self.bound[name] = members

    @property
    def exposed(self) -> dict[str, str]:
        if not hasattr(self, "_exposed"):
            self._exposed = {
                key: self.python_name(item) for *_, item, key, _ in getattr(self, "rust_rows", [])
            }
        return self._exposed

    @staticmethod
    def python_name(item) -> str:
        for attr in item["attrs"]:
            if m := re.match(r'py(?:o3|function|class|module)\(.*?\bname="([^"]+)"', attr):
                return m[1]
        return item["name"]

    def py_modules_named(self, name: str, near: str) -> list[str]:
        """Prefer the importer's own root when a dotted name exists twice."""
        paths = self.py.get(name, [])
        local = [p for p in paths if posixpath.dirname(p) == posixpath.dirname(near)]
        return local or paths

    def py_walk(self, path: str, parts: list[str], seen=None) -> set[str]:
        state = (path, tuple(parts))
        if seen is None:
            if state not in self.py_memo:
                self.py_memo[state] = frozenset(self._py_walk(path, parts, {state}))
            return set(self.py_memo[state])
        if state in seen:
            return set()
        seen.add(state)
        return self._py_walk(path, parts, seen)

    def _py_walk(self, path: str, parts: list[str], seen: set) -> set[str]:
        scope = self.py_scope[path]
        if not parts:
            return {scope["key"]}
        found: set[str] = set()
        head, rest = parts[0], parts[1:]
        for key in scope["names"].get(head, ()):
            found |= (
                set(scope["members"].get((head, rest[0]), ()))
                if rest and scope["members"].get((head, rest[0]))
                else {key}
            )
        for row in self.facts[path]["data"]["imports"]:
            if row["name"] == "*" or row["alias"] == head:
                found |= self.py_import(path, row, parts if row["name"] == "*" else rest, seen)
        if not found and scope["package"]:
            for name in {scope["name"], scope["short"]}:
                for child in self.py_modules_named(f"{name}.{head}", path):
                    found |= self.py_walk(child, rest, seen)
        return found

    def py_import(self, path, row, rest, seen=None) -> set[str]:
        name = self.py_absolute(path, row)
        steps = [] if row["name"] in (None, "*") else [row["name"]]
        if row["name"] is None and not row["whole"]:  # `import a.b` binds `a`
            full, rest = [row["alias"], *rest], []
            while full and ".".join(full) not in self.py and ".".join(full) not in self.bound:
                rest.insert(0, full.pop())
            name = ".".join(full)
        parts = [*steps, *rest]
        found: set[str] = set()
        if name in self.bound:
            if not parts:
                return {self.key("binding", name)}
            return set(self.bound[name].get(parts[0], ()))
        if parts and f"{name}.{parts[0]}" in self.bound:
            inner = self.bound[f"{name}.{parts[0]}"]
            return (
                set(inner.get(parts[1], ()))
                if len(parts) > 1
                else {self.key("binding", f"{name}.{parts[0]}")}
            )
        for target in self.py_modules_named(name, path):
            found |= self.py_walk(target, parts, seen)
        if not found and parts:
            for target in self.py_modules_named(f"{name}.{parts[0]}", path):
                found |= self.py_walk(target, parts[1:], seen)
        return found

    def py_absolute(self, path, row) -> str:
        name = row["module"]
        if row["level"]:
            scope = self.py_scope[path]
            base = scope["short"].split(".")
            drop = row["level"] - (1 if scope["package"] else 0)
            base = base[: len(base) - drop] if drop else base
            name = ".".join(filter(None, [*base, name]))
        return name

    def py_external(self, path: str, parts: list[str], seen: set) -> set[str]:
        """Dotted names outside the repository that a name may denote."""
        if (path, tuple(parts)) in seen or not parts:
            return set()
        seen.add((path, tuple(parts)))
        found: set[str] = set()
        head, rest = parts[0], parts[1:]
        for row in self.facts[path]["data"]["imports"]:
            if row["alias"] != head and (
                row["name"] != "*" or head in self.py_scope[path]["names"]
            ):
                continue
            name = self.py_absolute(path, row)
            if row["name"] == "*":
                steps = parts
            elif row["name"] is None:
                name, steps = (name, rest) if row["whole"] else (head, rest)
            else:
                steps = [row["name"], *rest]
            inside = self.py_modules_named(name, path)
            if len(parts) <= MAX_PATH and inside:
                for target in inside:
                    found |= self.py_external(target, steps, seen)
            else:
                found.add(".".join([name, *steps]))
        return found

    def python_edges(self):
        for path, scope in sorted(self.py_scope.items()):
            facts = self.facts[path]["data"]
            for row in facts["imports"]:
                rest = row["module"].split(".")[1:] if not row["whole"] else []
                targets = (
                    self.py_import(path, row, rest)
                    if row["name"] != "*"
                    else {
                        self.py_scope[p]["key"] for p in self.py_modules_named(row["module"], path)
                    }
                )
                self.many(scope["key"], targets, "imports")
                if row["name"] not in (None, "*"):
                    for target in targets:
                        alias = f"{scope['name']}.{row['alias']}"
                        self.symbols[target]["aliases"].append(alias)
            for item, key in [(facts["module"], scope["key"]), *scope["rows"]]:
                owner = ".".join(item.get("scope", []))
                outside: set[str] = set()
                for name in item["paths"]:
                    parts = name.split(".")
                    if parts[0] in ("self", "cls") and len(parts) > 1:
                        targets = set(scope["members"].get((owner, parts[1]), ()))
                    else:
                        targets = self.py_walk(path, parts)
                        outside |= self.py_external(path, parts, set())
                    self.many(key, targets, "references")
                    if self.symbols[key]["test"] and name in item.get("asserts", ()):
                        self.many(key, targets, "asserts")
                    if not targets and len(parts) > 1:
                        for target in self.by_method.get(parts[-1], ()):
                            self.edge(key, target, "references", NAME_ONLY)
                for name in item["methods"]:
                    for target in self.by_method.get(name, ()):
                        self.edge(key, target, "references", NAME_ONLY)
                self.outside(key, outside)
                self.mention(key, item["strings"], posixpath.dirname(path))

    # -- documents -------------------------------------------------------

    def documents(self):
        for path, fact in sorted(self.facts.items()):
            data, blob = fact["data"], self.entries[path].oid
            if fact["class"] == "markdown":
                kind = (
                    "adr"
                    if data["adr"]
                    else (
                        "specification"
                        if path.startswith(("specs/", "specifications/"))
                        else "document"
                    )
                )
                self.symbol(kind, path, path, blob, [1, data["lines"]], "git:" + blob, space="doc")
                titles: dict[str, int] = defaultdict(int)
                for section in data["sections"]:
                    titles[section["title"]] += 1
                    n = titles[section["title"]]
                    suffix = f" ({n})" if n > 1 else ""
                    self.symbol(
                        "section",
                        f"{path}#{section['title']}{suffix}",
                        path,
                        blob,
                        section["span"],
                        section["digest"],
                        space="section",
                    )
            elif fact["class"] == "json":
                kind = (
                    "json-schema"
                    if data["schema"]
                    else (
                        "specification"
                        if path.startswith(("specs/", "specifications/"))
                        else "json-document"
                    )
                )
                self.symbol(kind, path, path, blob, [1, data["lines"]], "git:" + blob, space="doc")
                for item in data["defs"]:
                    self.symbol(
                        "schema-definition", f"{path}#/$defs/{item['name']}", path, blob,
                        [1, data["lines"]], item["digest"], space="def", public=True,
                        signature=item["digest"],
                    )
                if data["id"]:
                    self.symbols[self.key("doc", path)]["aliases"].append(data["id"])
            elif fact["class"] == "workflow":
                self.symbol(
                    "workflow", path, path, blob, [1, data["lines"]], "git:" + blob, space="doc"
                )
                for job in data["jobs"]:
                    self.symbol(
                        "workflow-job",
                        f"{path}#{job['name']}",
                        path,
                        blob,
                        job["span"],
                        job["digest"],
                        space="job",
                    )
            else:
                continue
            self.edge(self.file(path), self.key("doc", path), "contains")

    def schema_ref(self, source, ref, path, ids):
        """To the definition a reference names if it exists, else to the whole schema."""
        name, _, pointer = ref.partition("#")
        target = path
        if name:
            joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
            target = ids.get(name) or joined
        parts = pointer.split("/")
        if parts[:2] == ["", "$defs"] and len(parts) > 2:
            part = unquote(parts[2]).replace("~1", "/").replace("~0", "~")
            definition = self.key("def", f"{target}#/$defs/{part}")
            if definition in self.symbols:
                self.edge(source, definition, "schema-ref")
                return
        if target in self.entries and target != path:
            self.edge(source, self.key("doc", target), "schema-ref")

    def document_edges(self):
        ids = {
            f["data"]["id"]: p
            for p, f in self.facts.items()
            if f["class"] == "json" and f["data"]["id"]
        }
        code: dict[str, set[str]] = defaultdict(set)
        for key, symbol in self.symbols.items():
            if symbol["kind"] in ("file", "module", "impl", "section", "document"):
                continue
            parts = re.split(r"::|\.", symbol["name"])
            if len(parts) > 1 and "/" not in symbol["name"]:
                code[parts[-1]].add(key)
                code[".".join(parts[-2:])].add(key)
        for path, fact in sorted(self.facts.items()):
            data, base, key = fact["data"], posixpath.dirname(path), self.key("doc", path)
            if fact["class"] == "markdown":
                counts: dict[str, int] = defaultdict(int)
                for section in data["sections"]:
                    counts[section["title"]] += 1
                    n = counts[section["title"]]
                    suffix = f" ({n})" if n > 1 else ""
                    child = self.key("section", f"{path}#{section['title']}{suffix}")
                    self.edge(key, child, "contains")
                    self.mention(child, section["mentions"], base)
                    for name in section["code"]:
                        parts = re.split(r"::|\.", name)
                        targets = code.get(".".join(parts[-2:]), set())
                        # A bare common word is not evidence of a reference.
                        if len(targets) == 1 and (
                            len(parts) > 1 or "_" in name or name != name.lower()
                        ):
                            self.edge(child, next(iter(targets)), "names")
                self.mention(key, data["mentions"], base)
            elif fact["class"] == "json":
                self.mention(key, data["mentions"], base)
                for item in data["defs"]:
                    child = self.key("def", f"{path}#/$defs/{item['name']}")
                    self.edge(key, child, "contains")
                    for ref in item["refs"]:
                        self.schema_ref(child, ref, path, ids)
                for ref in data["refs"]:
                    if ref.split("#")[0]:
                        self.schema_ref(key, ref, path, ids)
            elif fact["class"] == "workflow":
                for job in data["jobs"]:
                    child = self.key("job", f"{path}#{job['name']}")
                    self.edge(key, child, "contains")
                    self.mention(child, job["mentions"], base)
                    for need in job["needs"]:
                        self.edge(child, self.key("job", f"{path}#{need}"), "needs")
                    for use in job["uses"]:
                        name, _, rev = use.partition("@")
                        self.dependencies.append(
                            self.dep("action", path, job["name"], name, rev or None, "uses")
                        )
                self.mention(key, data["mentions"], base)
            elif fact["class"] in ("text", "cargo-manifest") and "mentions" in data:
                self.mention(self.file(path), data["mentions"], base)
