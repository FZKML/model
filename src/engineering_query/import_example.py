"""Reproducible, invented Core and OS revisions for the imported-file query."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fzkml_common import Record, sha256
from repo_index import MemorySource
from traceability import CORE_ID, OS_ID, edge, graph, node

from .demo import CORE, OS, request, summary
from .imports import PinImports
from .world import World

FOLDER = "fixtures/pilot"
PIN = f"{FOLDER}/PIN"
SUMS = f"{FOLDER}/SHA256SUMS"
FILES = ["src/lib.rs", *(f"specs/vector-{n:02}.json" for n in range(1, 16))]
CHANGED = set(FILES[:2])
REVIEW = "reviews/pilot.txt"
CHECKS = "tests/pilot.txt"
KERNEL = "kernel/src/lib.rs"
ARTIFACT = "os:pilot"

_PINNED = {path: f'{{"value":{index}}}\n' for index, path in enumerate(FILES)}
_PINNED[FILES[0]] = "pub fn normalize() -> u8 { 1 }\n"


def _checksums(files: dict[str, str]) -> str:
    return "".join(f"{sha256(text.encode())[7:]}  upstream/{path}\n" for path, text in sorted(files.items()))


def make_data(*, pin_lines: list[str] | None = None, drift: bool = False, drop: bool = False, repin: bool = False) -> dict[str, Any]:
    template = json.loads((Path(__file__).parent / "examples/world.json").read_bytes())
    for grant in template["grants"]:
        grant["paths"] = None
    changed = {FILES[0]: "pub fn normalize() -> u8 { 2 }\n", FILES[1]: '{"value":99}\n'}
    old = MemorySource(CORE, _PINNED, "synthetic r1").commit
    current = dict(_PINNED)
    if drift:
        current[FILES[1]] = changed[FILES[1]]
    os_files = {
        PIN: "\n".join(pin_lines if pin_lines is not None else
                        ["# Imported fixtures", f"repository=https://{CORE}", f"commit={old}"]) + "\n",
        SUMS: _checksums(current),
        REVIEW: "The pilot fixture review covers the original inputs.\n",
        CHECKS: "The pilot checks the imported files.\n",
        KERNEL: "pub fn normalize() -> u8 { 98 }\n",
        **{f"{FOLDER}/upstream/{path}": content for path, content in current.items()},
    }

    def revision(name: str, files: dict[str, str | None]) -> dict[str, Any]:
        return {"name": name, "files": [
            {"path": path, "lines": body.splitlines() if body is not None else None}
            for path, body in sorted(files.items())
        ]}

    os_history = [revision("r1", os_files)]
    if drop:
        del current[FILES[1]]
        os_history.append(revision("r2", {SUMS: _checksums(current), f"{FOLDER}/upstream/{FILES[1]}": None}))
    if repin:
        updated = _PINNED | changed
        candidate = MemorySource(CORE, updated, "synthetic r2").commit
        os_history.append(revision("r2", {
            PIN: f"repository=https://{CORE}\ncommit={candidate}\n",
            SUMS: _checksums(updated),
            **{f"{FOLDER}/upstream/{path}": content for path, content in changed.items()},
        }))
    template["repositories"] = [
        {"id": name, "revisions": history, "features": [], "contracts": [], "rules": [], "obligations": [],
         "claims": {"nodes": [], "edges": []}}
        for name, history in ((CORE, [revision("r1", _PINNED), revision("r2", changed)]), (OS, os_history))
    ]
    return template


def register(world: World, os_label: str = "r1", *, core_label: str = "r1", stale: bool = False) -> PinImports:
    os_commit, core_commit = world.commits[OS, os_label], world.commits[CORE, core_label]
    owner = world.workspace.get(OS, os_commit)
    upstream = world.workspace.get(CORE, core_commit)
    assert owner is not None and upstream is not None
    os_files = {entry.path: owner.source.blob(entry.oid) for entry in owner.source.entries}
    source_files = {entry.path: upstream.source.blob(entry.oid) for entry in upstream.source.entries}
    places = (("os:pilot-test", CHECKS), ("os:pilot-review", REVIEW))
    nodes = [
        node(ARTIFACT, "fixture", "os", repository_id=OS_ID, revision=os_commit,
             digest=sha256(b"changed manifest" if stale else os_files[SUMS]), status="MERGED"),
        node("os:pilot-test", "verification_scope", "os", repository_id=OS_ID, revision=os_commit,
             digest=sha256(os_files[CHECKS]), status="MERGED"),
        node("os:pilot-review", "review", "os", repository_id=OS_ID, revision=os_commit,
             digest=sha256(os_files[REVIEW]), status="MERGED"),
        node("os:kernel", "crate", "os", repository_id=OS_ID, revision=os_commit,
             digest=sha256(os_files[KERNEL]), status="MERGED"),
    ]
    links = [edge("os:pilot-test", ARTIFACT), edge("os:pilot-review", "os:pilot-test")]
    for path in FILES:
        if f"{FOLDER}/upstream/{path}" not in os_files:
            continue
        name = f"core:{path}"
        nodes.append(node(name, "fixture", "core", repository_id=CORE_ID, revision=core_commit,
                          digest=sha256(source_files[path]), status="MERGED"))
        links.append(edge(ARTIFACT, name))
    record: Record = graph(nodes, links, subject=f"synthetic:imports:{os_label}", created_at=world.now)
    entry = PinImports(OS, CORE, FOLDER, ARTIFACT, record, places)
    world.workspace.register_imports(os_commit, entry)
    return entry


def replay() -> dict[str, Any]:
    world = World(make_data())
    access = world.access()
    asked = request(world, "regression", None, "r2", "r1")
    before = world.engine.ask(access, asked, world.now)
    register(world)
    after = world.engine.ask(access, asked, world.now)
    world.engine.check(access, asked, after, world.now)
    changes = [row for row in after["payload"]["items"] if "candidate_bytes_changed" in row["notes"]]
    return {"without_import_graph": summary(before), "with_import_graph": summary(after),
            "candidate_byte_deltas": len(changes),
            "kernel_impact": sum(KERNEL == item["citation"]["path"] for item in after["payload"]["items"])}
