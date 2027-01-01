"""Author the fixture bytes and the independent oracle. No query or index results enter the oracle."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from engineering_query.demo import CORE, OS, WORLD
from fzkml_common import loads
from repo_index import MemorySource

LIB, MANIFEST, TEST, CLAIM = "src/lib.rs", "Cargo.toml", "tests/example.rs", "claims/claims.json"
FAMILIES = ("changed_tests", "citations", "core_os_imports", "missing_evidence", "rust_features", "scoped_claims")


@dataclass(frozen=True)
class Need:
    repository: str
    revision: str
    path: str
    role: str
    state: str
    line: str


@dataclass(frozen=True)
class Side:
    head: str
    os_head: str
    base: str | None
    reason: str
    needs: tuple[Need, ...]
    gateway_reason: str | None = None


@dataclass(frozen=True)
class Scenario:
    id: str
    family: str
    fact: str
    world: dict[str, Any]
    question: str
    symbol: str
    before: Side
    after: Side

    def sources(self) -> dict[tuple[str, str], MemorySource]:
        """Materialize the oracle's exact files without consulting the index, retrieval, or gateway."""
        output = {}
        for repository in self.world["repositories"]:
            files: dict[str, str] = {}
            for revision in repository["revisions"]:
                for row in revision["files"]:
                    if row["lines"] is None:
                        del files[row["path"]]
                    else:
                        files[row["path"]] = "".join(line + "\n" for line in row["lines"])
                key = repository["id"], revision["name"]
                output[key] = MemorySource(key[0], files.copy(), f"synthetic {key[1]}")
        return output


def revision(name: str, files: Mapping[str, str | None]) -> dict[str, Any]:
    return {"name": name, "files": [
        {"path": path, "lines": text.splitlines() if text is not None else None}
        for path, text in sorted(files.items())
    ]}


def repository(name: str, one: Mapping[str, str], two: Mapping[str, str | None]) -> dict[str, Any]:
    return {"id": name, "revisions": [revision("r1", one), revision("r2", two)],
            "features": [], "contracts": [], "rules": [], "obligations": [], "claims": {"nodes": [], "edges": []}}


def _scoped(world: dict[str, Any], n: int, id_: str) -> Scenario:
    core = world["repositories"][0]
    values = [n + 1, n + 2]
    for node in core["claims"]["nodes"]:
        scope = node["scope"]
        if scope is not None and scope["predicate"] == "overflow_is_refused":
            scope["parameters"][0]["values"] = values
    rows = core["revisions"][0]["files"]
    code = next(row for row in rows if row["path"] == LIB)["lines"]
    at = code.index("    a.checked_add(b)")
    new_code = [*code[:at], f"    a.checked_add(b).filter(|sum| *sum != {n + 10})", *code[at + 1:]]
    core["revisions"][1] = {"name": "r2", "files": [{"path": LIB, "lines": new_code}]}
    # Only the implementation changed. The older scoped evidence is exactly the same bytes.
    claim = "claim:sum-refuses-overflow"
    line = next(line for row in rows if row["path"] == CLAIM for line in row["lines"] if f'"{claim}"' in line)
    return Scenario(id_, "scoped_claims", "implementation_dependency_changed", world, "evidence", claim,
                    Side("r1", "r1", None, "answered", (Need(CORE, "r1", CLAIM, "claim", "supported", line),)),
                    Side("r2", "r1", None, "claim_not_supported", (
                        Need(CORE, "r2", CLAIM, "claim", "insufficient", line),
                    ), "claim_not_supported"))


def make(family: str, n: int) -> Scenario:
    world = loads(WORLD.read_bytes())
    id_ = f"{family}-{n:02d}"
    if family == "scoped_claims":
        return _scoped(world, n, id_)
    target, test = f"sample_{n:02d}", f"check_{n:02d}"
    old_line = f"pub fn {target}() -> u64 {{ {n + 101} }}"
    new_line = f"pub fn {target}() -> u64 {{ {n + 102} }}"
    files = {MANIFEST: '[package]\nname = "calc"\n[features]\ndefault = []\nfast = []\nslow = []\n', LIB: old_line + "\n"}
    core = repository(CORE, files, {LIB: new_line + "\n"})
    os_repo = repository(OS, {MANIFEST: '[package]\nname = "kernel"\n', LIB: "pub fn standby() {}\n"}, {})
    world["repositories"] = [core, os_repo]
    for grant in world["grants"]:
        grant["paths"] = None
    world["grants"][0]["paths"] = [MANIFEST, LIB, TEST]
    # Deliberately never granted. Neither source text nor its digest appears in reports.
    core["revisions"][0]["files"].append({"path": "src/restricted.rs", "lines": ["// PRIVATE_REPLAY_CANARY"]})
    question, fact = "definition", "definition_value_changed"
    before = Side("r1", "r1", None, "answered", (Need(CORE, "r1", LIB, "definition", "active", old_line),))
    after = Side("r2", "r1", None, "answered", (Need(CORE, "r2", LIB, "definition", "active", new_line),))
    if family == "rust_features":
        fact = "required_cargo_feature_changed"
        core["features"] = [{"package": "calc", "features": ["fast"]}]
        for row, name in zip(core["revisions"], ("fast", "slow"), strict=True):
            next(item for item in row["files"] if item["path"] == LIB)["lines"] = [f'#[cfg(feature = "{name}")]', old_line]
        after = Side("r2", "r1", None, "answered", (Need(CORE, "r2", LIB, "definition", "inactive", old_line),))
    elif family == "missing_evidence":
        fact = "definition_removed"
        core["revisions"][1] = revision("r2", {LIB: None})
        after = Side("r2", "r1", None, "no_readable_answer", ())
    elif family == "changed_tests":
        question, fact = "changes", "test_assertion_changed"
        old_test = f"fn {test}() {{ assert_eq!(calc::{target}(), {n + 101}); }}"
        target = test
        new_test = old_test.replace(f", {n + 101}", f", {n + 102}")
        core["revisions"][0]["files"].append({"path": TEST, "lines": ["#[test]", old_test]})
        core["revisions"][1] = revision("r2", {TEST: f"#[test]\n{new_test}\n"})
        core["revisions"][0]["name"] = "r0"
        core["revisions"].insert(1, revision("r1", {}))
        before = Side("r1", "r1", "r0", "answered", (
            Need(CORE, "r0", TEST, "before", "unchanged", old_test),
            Need(CORE, "r1", TEST, "after", "unchanged", old_test),
        ))
        after = Side("r2", "r1", "r0", "answered", (
            Need(CORE, "r0", TEST, "before", "changed", old_test),
            Need(CORE, "r2", TEST, "after", "changed", new_test),
        ))
    elif family == "core_os_imports":
        question, fact = "dependencies", "cargo_pin_changed"
        core["revisions"][1] = revision("r2", {})
        target = f"frame_{n:02d}"
        core_files = {**files, "src/restricted.rs": "// PRIVATE_REPLAY_CANARY\n"}
        core_head = MemorySource(CORE, core_files, "synthetic r1").commit

        def dependency(pin: str) -> str:
            return f'calc = {{ git = "https://{CORE}", rev = "{pin}" }}'

        cargo = '[package]\nname = "kernel"\n[dependencies]\n'
        os_repo["revisions"] = [
            revision("r1", {MANIFEST: cargo + dependency(core_head) + "\n",
                            LIB: f"use calc::sample_{n:02d};\npub fn {target}() -> u64 {{ sample_{n:02d}() }}\n"}),
            revision("r2", {MANIFEST: cargo + dependency("f" * 40) + "\n"}),
        ]
        before = Side("r1", "r1", None, "answered", (
            Need(OS, "r1", MANIFEST, "dependency", "pinned_here", dependency(core_head)),
            Need(CORE, "r1", LIB, "dependency", "resolved", old_line),
        ))
        after = Side("r1", "r2", None, "answered", (
            Need(OS, "r2", MANIFEST, "dependency", "pinned_elsewhere", dependency("f" * 40)),
        ), "evidence_conflicts")
    return Scenario(id_, family, fact, world, question, target, before, after)
