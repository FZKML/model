"""PIN import evidence from checked release graphs and already-authorized revision views."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, sha256
from repo_index.text import split_lines
from traceability import CORE_ID, OS_ID, consumed, edge, graph, impact

from .citations import Citation, cite
from .workspace import View

_COMMIT = re.compile(r"[0-9a-f]{40}")
_SUM = re.compile(r"([0-9a-f]{64})  upstream/(.+)")
_JUDGEMENTS = {"attestation", "claim", "review"}
_IMPACT_KINDS = _JUDGEMENTS | {"verification_scope", "configuration", "spec"}


@dataclass(frozen=True)
class PinImports:
    """Operator registration for one release graph's imported-file artifact.

    The artifact binds the folder's SHA256SUMS. Optional graph locations let the
    query cite particular downstream records whose own bytes can be verified.
    """

    consumer: str
    upstream: str
    folder: str
    artifact: str
    record: Record
    locations: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class File:
    view: View
    path: str
    digest: str

    def citation(self, subject: str, line: int = 1) -> Citation:
        return cite(self.view, self.path, (line, line), subject)


@dataclass(frozen=True)
class Pin:
    entry: PinImports
    view: View
    manifest: File
    line: int
    upstream: str
    sums: File
    inventory: dict[str, tuple[str, int]]
    nodes: dict[str, dict[str, Any]]
    sources: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Relation:
    pin: Pin
    path: str
    source: File
    target: File
    graph_node: dict[str, Any]

    @property
    def subject(self) -> str:
        # A visible edge has an identity independent of the order of graph nodes.
        value = [self.pin.entry.consumer, self.pin.view.source.commit, self.pin.manifest.path,
                 self.pin.manifest.digest, self.pin.entry.upstream, self.pin.upstream, self.path,
                 self.source.view.blobs[self.path], self.target.path, self.target.view.blobs[self.target.path]]
        return f"import:{sha256(canonical(value))[7:]}"


def _read(view: View, path: str) -> tuple[File, list[str]] | None:
    if view.modes.get(path) not in {"100644", "100755"}:
        return None
    raw = view.source.blob(view.blobs[path])
    try:
        lines = split_lines(raw.decode())
    except UnicodeDecodeError:
        return None
    if not lines:
        return None
    return File(view, path, sha256(raw)), lines


def _safe_path(path: str) -> bool:
    return all(part not in {"", ".", ".."} for part in path.split("/")) and not any(
        c in path for c in ("\\", "\x00", "\r", "\n")
    )


def checked_pin(entry: PinImports, view: View, revoked: Callable[[str], bool]) -> Pin | None:
    """Return no evidence for stale, ambiguous, revoked or inaccessible bindings."""
    if not _safe_path(entry.folder):
        return None
    try:
        sources = consumed(entry.record, entry.artifact)
    except ContractError:
        return None
    if revoked(entry.record["envelope"]["digest"]):
        return None
    payload = entry.record["payload"]
    nodes = {item["id"]: item for item in payload["nodes"]}
    artifact = nodes[entry.artifact]
    if (artifact["repository_id"], artifact["revision"], artifact["kind"]) != (
        OS_ID, view.source.commit, "fixture",
    ) or artifact["status"] == "CANDIDATE":
        return None
    pin_read = _read(view, f"{entry.folder}/PIN")
    sums_read = _read(view, f"{entry.folder}/SHA256SUMS")
    if pin_read is None or sums_read is None:
        return None
    manifest, pin_lines = pin_read
    sums, sum_lines = sums_read
    if sums.digest != artifact["digest"]:
        return None
    pins = [(line, value[7:]) for line, value in enumerate(pin_lines, 1) if value.startswith("commit=")]
    repositories = [value[11:] for value in pin_lines if value.startswith("repository=")]
    # GitHub's canonical repository IDs are lowercase in repo_index. Historical
    # PIN URLs preserve the owner and repository spellings.
    if entry.upstream.startswith("github.com/"):
        repositories = [url.lower() for url in repositories]
    if len(pins) != 1 or repositories != [f"https://{entry.upstream}"]:
        return None
    line, revision = pins[0]
    if not _COMMIT.fullmatch(revision):
        return None
    direct = {item["target"] for item in payload["edges"] if item["source"] == entry.artifact}
    # The revision graph can additionally attest the PIN's bytes directly.
    pin_node = nodes.get(f"os:{manifest.path}")
    if pin_node is not None and (pin_node["id"] not in direct or pin_node["revision"] != view.source.commit
                                 or pin_node["digest"] != manifest.digest):
        return None
    imported = {}
    for number, content in enumerate(sum_lines, 1):
        match = _SUM.fullmatch(content)
        if match is None or not _safe_path(match[2]) or match[2] in imported:
            return None
        imported[match[2]] = (f"sha256:{match[1]}", number)
    bound = {
        row["id"][5:]: row for row in sources
        if row["id"] in direct and row["id"].startswith("core:") and row["repository_id"] == CORE_ID
        and row["kind"] in {"fixture", "spec"}
    }
    return Pin(entry, view, manifest, line, revision, sums, imported, nodes, bound)


def relations(pin: Pin, upstream: View, paths: Iterable[str]) -> Iterable[Relation]:
    for path in sorted(set(paths) & pin.inventory.keys() & pin.sources.keys()):
        node = pin.sources[path]
        if node["revision"] != pin.upstream or node["status"] == "CANDIDATE":
            continue
        source = _read(upstream, path)
        target = _read(pin.view, f"{pin.entry.folder}/upstream/{path}")
        if source is None or target is None:
            continue
        if source[0].digest != node["digest"] or target[0].digest != pin.inventory[path][0]:
            continue
        yield Relation(pin, path, source[0], target[0], node)


def candidate(relation: Relation, view: View) -> File | None:
    read = _read(view, relation.path)
    return read[0] if read else None


def projected_impact(
    relation: Relation, newer: File, now: str, revoked: Callable[[str], bool],
) -> Iterable[tuple[File, str, str]]:
    """Use #41 invalidation only over graph nodes with authorized byte evidence.

    Hidden intermediate nodes cannot connect a visible review to this import.
    The two projected graphs are hypothetical and carry no release standing.
    """
    pin, entry = relation.pin, relation.pin.entry
    source_id = relation.graph_node["id"]
    held = {source_id: relation.source, entry.artifact: pin.sums}
    places = Counter(name for name, _ in entry.locations)
    for name, path in entry.locations:
        node = pin.nodes.get(name)
        if (name in held or places[name] != 1 or node is None or node["kind"] not in _IMPACT_KINDS
                or node["repository_id"] != OS_ID or node["revision"] != pin.view.source.commit
                or revoked(node["digest"])):
            continue
        found = _read(pin.view, path)
        if found and found[0].digest == node["digest"]:
            held[name] = found[0]
    if len(held) == 2:
        return
    nodes = {name: pin.nodes[name] | {"status": "UNKNOWN", "release": None} for name in held}
    links = [
        edge(row["source"], row["target"], row["features"])
        for row in entry.record["payload"]["edges"] if row["source"] in held and row["target"] in held
    ]
    before = graph(nodes.values(), links, created_at=now, subject="import:before")
    nodes[source_id] = nodes[source_id] | {"revision": newer.view.source.commit, "digest": newer.digest}
    after = graph(nodes.values(), links, created_at=now, subject="import:candidate")
    report = impact(before, after, created_at=now)["payload"]
    for row in report["requalify"]:
        name = row["id"]
        if name not in {source_id, entry.artifact}:
            status = "historical_if_upgraded" if name in report["historical"] else "requalify_if_upgraded"
            yield held[name], row["kind"], status
