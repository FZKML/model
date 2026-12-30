"""Which immutable Core assets an OS artifact consumed, and what a change voids (#41). See README.md."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, Record, payload_digest, reference, seal, validate, verify

__all__ = ["CORE_ID", "OS_ID", "consumed", "edge", "graph", "impact", "node", "outdated", "trace", "verify_graph"]

# GitHub's numeric ids of FZKML/fzkml and FZKML/fzkml-os, which survive a rename. Read from metadata.
CORE_ID = 1469330838
OS_ID = 1487579854

_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
# Verdicts about something, as opposed to things that are built or read.
_JUDGEMENTS = ("attestation", "claim", "review")
# Kinds that graph-1.0.0 does not have. A graph without them keeps that version and its digest.
_ADDED = ("build_target", "configuration", "verification_scope")
# What a trace must name, and the reason given when that kind of input changed.
_WANTED = {
    "build_target": "build_target_changed", "configuration": "configuration_changed", "feature_lock": "dependency_changed",
    "fixture": "fixture_changed", "spec": "specification_changed", "toolchain": "toolchain_changed",
    "verification_scope": "verification_scope_changed",
}


def node(
    id: str, kind: str, side: str, *, repository_id: int | None, revision: str, digest: str,
    status: str = "UNKNOWN", release: str | None = None, features: Iterable[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(revision, str) or not _COMMIT.match(revision):
        # A tag, a branch or a short id can point somewhere else tomorrow.
        raise ContractError("moving_reference")
    return {
        "id": id, "kind": kind, "side": side, "repository_id": repository_id, "revision": revision,
        "digest": digest, "status": status, "release": release,
        "features": None if features is None else sorted(set(features)),
    }


def edge(source: str, target: str, features: Iterable[str] | None = None) -> dict[str, Any]:
    """``source`` consumes ``target``. ``features`` are those the consumer asked for."""
    return {"source": source, "target": target,
            "features": None if features is None else sorted(set(features))}


def _check(payload: Mapping[str, Any]) -> None:
    nodes = {item["id"]: item for item in payload["nodes"]}
    if len(nodes) != len(payload["nodes"]):
        raise ContractError("duplicate_node")
    pairs = [(item["source"], item["target"]) for item in payload["edges"]]
    if len(set(pairs)) != len(pairs):
        raise ContractError("duplicate_edge")
    sides: dict[int | None, str] = {}
    for item in nodes.values():
        # One repository is on one side, so nothing can be relabelled to turn an edge around.
        if sides.setdefault(item["repository_id"], item["side"]) != item["side"] \
                or (item["repository_id"] == CORE_ID) != (item["side"] == "core"):
            raise ContractError("wrong_side")
    out: dict[str, list[str]] = {name: [] for name in nodes}
    for item in payload["edges"]:
        source, target = nodes.get(item["source"]), nodes.get(item["target"])
        if source is None or target is None:
            raise ContractError("unknown_node")
        if source["side"] == "core" and target["side"] == "os":
            raise ContractError("reverse_dependency")
        if item["features"] != target["features"]:
            raise ContractError("feature_drift")
        out[item["source"]].append(item["target"])
    for item in nodes.values():
        if item["status"] == "RELEASED" and item["repository_id"] is None:
            raise ContractError("release_unbound")
        if item["status"] == "RELEASED" and item["kind"] != "release":
            release = nodes.get(item["release"] or "")
            if release is None or release["kind"] != "release" or release["status"] != "RELEASED" \
                    or release["repository_id"] != item["repository_id"] \
                    or release["revision"] != item["revision"]:
                raise ContractError("release_unbound")
            if release["id"] not in out[item["id"]]:
                out[item["id"]].append(release["id"])
        elif item["release"] is not None:
            # Something that names a release but is not one of its assets.
            raise ContractError("unmerged_as_released")
    state = dict.fromkeys(nodes, 0)
    unsettled: set[str] = set()  # not merged, or resting on something that is not
    for start in nodes:
        stack = [(start, iter(out[start]))] if not state[start] else []
        state[start] = state[start] or 1
        while stack:
            name, following = stack[-1]
            for target_id in following:
                if state[target_id] == 1:
                    raise ContractError("dependency_cycle")
                if state[target_id] == 0:
                    state[target_id] = 1
                    stack.append((target_id, iter(out[target_id])))
                    break
            else:
                state[name] = 2
                item = nodes[name]
                if item["status"] in ("CANDIDATE", "UNKNOWN") or unsettled.intersection(out[name]):
                    unsettled.add(name)
                    if item["status"] == "RELEASED" and item["kind"] not in _JUDGEMENTS:
                        raise ContractError("unreleased_dependency")
                stack.pop()


def graph(
    nodes: Iterable[Mapping[str, Any]], edges: Iterable[Mapping[str, Any]], *, created_at: str,
    subject: str, previous: Record | None = None,
) -> Record:
    """Seal a graph. One that breaks a rule is refused, not repaired."""
    payload: dict[str, Any] = {"nodes": [dict(item) for item in nodes], "edges": [dict(item) for item in edges]}
    version = "1.1.0" if any(item.get("kind") in _ADDED for item in payload["nodes"]) else "1.0.0"
    payload["schema_version"] = version
    validate(payload, f"release_link/graph-{version}.json")
    payload["nodes"].sort(key=lambda item: item["id"])
    payload["edges"].sort(key=lambda item: (item["source"], item["target"]))
    _check(payload)
    unknown = any(item["status"] == "UNKNOWN" for item in payload["nodes"])
    unnamed = any(item["repository_id"] is None for item in payload["nodes"])
    released = any(item["kind"] == "release" and item["status"] == "RELEASED"
                   for item in payload["nodes"])
    return seal(
        kind="release_link.graph", subject_id=subject, payload=payload, purpose="evidence",
        actor={"id": "tool:traceability", "role": "producer"}, policy_epoch=0, created_at=created_at,
        outcome="NO_DECISION",
        reasons=["graph_only", *(["status_unknown"] if unknown else []),
                 *(["repository_id_unknown"] if unnamed else []),
                 *([] if released else ["no_release_known"])],
        invalidated_by=["feature_changed", "release_changed", "revision_changed"], previous=previous,
    )


def consumed(record: Record, image: str) -> list[dict[str, Any]]:
    """Every Core asset an OS artifact depends on, directly or not."""
    return [item for item in _closure(record, image)[0] if item["side"] == "core"]


def verify_graph(record: Record) -> Mapping[str, Any]:
    """Verify the envelope and graph invariants before using any graph contents."""
    verify(record)
    if record["envelope"]["kind"] != "release_link.graph":
        raise ContractError("unknown_kind")
    payload = record["payload"]
    _check(payload)
    return payload


def _links(payload: Mapping[str, Any]) -> dict[tuple[str, str], Any]:
    """A bound release is an input even when the writer did not add an explicit edge."""
    links = {(item["source"], item["target"]): item["features"] for item in payload["edges"]}
    for item in payload["nodes"]:
        if item["release"] is not None:
            links.setdefault((item["id"], item["release"]), None)
    return links


def _closure(record: Record, image: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return _reachable(verify_graph(record), image)


def _reachable(payload: Mapping[str, Any], image: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = {item["id"]: item for item in payload["nodes"]}
    if image not in nodes:
        raise ContractError("unknown_node")
    links = _links(payload)
    targets: dict[str, list[str]] = {}
    for source, target in links:
        targets.setdefault(source, []).append(target)
    seen, queue = {image}, [image]
    while queue:
        for target in targets.get(queue.pop(), ()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return [nodes[name] for name in sorted(seen)], [
        {"source": source, "target": target, "features": features}
        for (source, target), features in sorted(links.items()) if source in seen
    ]


def trace(record: Record, artifact: str, *, created_at: str) -> Record:
    """Connect one OS artifact to the exact things it was made from and checked with.

    Only the artifact's own bound release makes it ``RELEASED``. Merged code is ``DEVELOPMENT``.
    """
    inputs, edges = _closure(record, artifact)
    subject = next(item for item in inputs if item["id"] == artifact)
    if subject["side"] != "os":
        raise ContractError("wrong_side")
    below = [item for item in inputs if item is not subject]
    kinds = {item["kind"] for item in below}
    core = sorted({item["revision"] for item in below if item["side"] == "core"})
    missing = sorted([*(kind for kind in _WANTED if kind not in kinds), *([] if core else ["core_revision"])])
    standing = {"RELEASED": "RELEASED", "UNKNOWN": "UNKNOWN"}.get(subject["status"], "DEVELOPMENT")
    unreleased = [item["id"] for item in below if item["status"] != "RELEASED"]
    return seal(
        kind="release_link.trace", subject_id=f"trace:{artifact}",
        payload={
            "schema_version": "1.0.0", "artifact": artifact, "graph": record["envelope"]["digest"],
            "os_revision": subject["revision"], "core_revisions": core, "standing": standing,
            "release": subject["release"], "unreleased_inputs": unreleased, "inputs": inputs,
            "closure": payload_digest({"nodes": inputs, "edges": edges}), "missing": missing,
        },
        purpose="evidence", actor={"id": "tool:traceability", "role": "producer"}, policy_epoch=0,
        created_at=created_at, inputs=[reference("graph", record)], outcome="NO_DECISION",
        reasons=["trace_only", *(["inputs_missing"] if missing else []),
                 *([] if standing == "RELEASED" else ["not_a_release"])],
        invalidated_by=[*set(_WANTED.values()), "artifact_changed", "release_changed", "revision_changed"],
    )


def outdated(found: Record, record: Record) -> list[str]:
    """Why a trace no longer describes its artifact in this graph. Empty means it still does.

    Evidence bound to a trace is current only while this is empty.
    """
    verify(found)
    if found["envelope"]["kind"] != "release_link.trace":
        raise ContractError("unknown_kind")
    name, old = found["payload"]["artifact"], {item["id"]: item for item in found["payload"]["inputs"]}
    payload = verify_graph(record)
    if name not in {item["id"] for item in payload["nodes"]}:
        return ["artifact_removed"]
    inputs, edges = _reachable(payload, name)
    if payload_digest({"nodes": inputs, "edges": edges}) == found["payload"]["closure"]:
        return []
    new = {item["id"]: item for item in inputs}
    reasons = set()
    for key in old.keys() | new.keys():
        before, after = old.get(key), new.get(key)
        if before and after:
            if before["revision"] != after["revision"]:
                reasons.add("revision_changed")
            if (before["status"], before["release"]) != (after["status"], after["release"]):
                reasons.add("release_changed")
            if all(before[field] == after[field] for field in ("kind", "side", "repository_id", "digest", "features")):
                continue
        for item in (before, after):
            if item is not None:
                reason = "artifact_changed" if key == name else _WANTED.get(item["kind"], "dependency_changed")
                reasons.add("release_changed" if item["kind"] == "release" else reason)
    # The same things, connected in another way.
    return sorted(reasons or {"dependency_changed"})


def impact(before: Record, after: Record, *, created_at: str) -> Record:
    """What stops being current when one graph replaces another.

    Everything that reaches a changed node, in either graph, is void. Old
    reviews, attestations and claims stay as history and are listed for
    requalification.
    """
    previous, current = verify_graph(before), verify_graph(after)
    old = {item["id"]: item for item in previous["nodes"]}
    new = {item["id"]: item for item in current["nodes"]}
    changed: dict[str, str] = {}
    for name in sorted(old.keys() | new.keys()):
        if name not in new:
            changed[name] = "removed"
        elif name not in old:
            changed[name] = "added"
        elif old[name] != new[name]:
            changed[name] = "modified"

    links, relinked = _links(previous), _links(current)
    # A consumer whose own dependencies changed is itself changed, with the same bytes or not.
    for pair in sorted(links.keys() | relinked.keys()):
        if (pair in links) != (pair in relinked) or links.get(pair) != relinked.get(pair):
            changed.setdefault(pair[0], "modified")

    consumers: dict[str, set[str]] = {}
    for source, target in links.keys() | relinked.keys():
        consumers.setdefault(target, set()).add(source)
    because: dict[str, set[str]] = {}
    for origin in changed:
        queue, seen = [origin], {origin}
        while queue:
            for source in consumers.get(queue.pop(), ()):
                if source not in seen:
                    seen.add(source)
                    queue.append(source)
        for name in seen:
            because.setdefault(name, set()).add(origin)
    invalidated = sorted(name for name in because if name in old)
    return seal(
        kind="release_link.impact",
        subject_id=f"impact:{before['envelope']['digest'][7:]}..{after['envelope']['digest'][7:]}",
        payload={
            "schema_version": max(before["payload"]["schema_version"], after["payload"]["schema_version"]), "before": before["envelope"]["digest"],
            "after": after["envelope"]["digest"],
            "changed": [{"id": name, "change": how} for name, how in sorted(changed.items())],
            "invalidated": invalidated,
            "historical": [name for name in invalidated if old[name]["kind"] in _JUDGEMENTS],
            "requalify": [
                {"id": name, "kind": new[name]["kind"], "because": sorted(because[name])}
                for name in sorted(because) if name in new
            ],
        },
        purpose="evidence", actor={"id": "tool:traceability", "role": "producer"}, policy_epoch=0,
        created_at=created_at, inputs=[reference("after", after), reference("before", before)],
        outcome="NO_DECISION", reasons=["requalification_needed" if because else "nothing_changed"],
        invalidated_by=["graph_changed"],
    )
