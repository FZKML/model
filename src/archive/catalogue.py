"""Walk a provider once and record assets, occurrences and every blind spot.

An asset is content. An occurrence is a place where it was seen. Identical
bytes in two folders are one asset and two occurrences, and never two pieces of
research. A provider-native document has no stable bytes, so its asset is the
provider revision, and each export is a separate asset linked to it.
"""

import hashlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from fzkml_common import ContractError, canonical, sha256
from recovery import screen

from .members import read_members

MAX_VISITS = 100_000
MAX_DEPTH = 100
ZIP_TYPES = ("application/zip", "application/x-zip-compressed")


@dataclass(frozen=True)
class Item:
    """One provider entry. `object` is the provider's id, not a name or a link."""

    object: str
    name: str
    kind: str  # folder, file, native, shortcut
    revision: str = "1"
    media_type: str = "application/octet-stream"
    modified_at: str = "2030-01-01T00:00:00Z"
    visibility: str = "unknown"
    target: str | None = None
    declared_digest: str | None = None
    export_of: tuple[str, str] | None = None


@dataclass(frozen=True)
class Page:
    items: tuple[Item, ...]
    next_token: str | None = None
    complete: bool = True


class Provider(Protocol):
    """Read-only. Raises ContractError when an object cannot be read."""

    name: str

    def page(self, container: str, token: str | None) -> Page: ...
    def item(self, object: str) -> Item: ...
    def read(self, object: str, revision: str) -> bytes: ...


def stable_id(prefix: str, *parts: str | None) -> str:
    body = hashlib.sha256(b"fzkml.archive.v1\n" + canonical(list(parts))).hexdigest()
    return f"{prefix}:{body}"


def occurrence_id(row: dict[str, Any]) -> str:
    keys = ("scope", "provider", "parent", "place", "object", "revision")
    return stable_id("occurrence", *(row[k] for k in keys))


def _stricter(*routes: str) -> str:
    return min(routes, key=("restricted", "transport", "research").index)


class _Walk:
    def __init__(self, provider: Provider, permitted: Iterable[str]) -> None:
        self.provider = provider
        self.permitted = sorted(set(permitted))
        self.assets: dict[str, dict[str, Any]] = {}
        self.occurrences: dict[str, dict[str, Any]] = {}
        self.gaps: list[dict[str, str]] = []
        self.native: dict[str, str] = {}  # object -> current revision
        self.expanded: set[str] = set()
        self.visits = 0

    def gap(self, code: str, scope: str, where: str) -> None:
        row = {"code": code, "scope": scope, "where": where}
        if row not in self.gaps:
            self.gaps.append(row)

    def folder(
        self, scope: str, container: str, above: tuple[str, ...], route: str = "research"
    ) -> None:
        # Shortcuts that fan out and rejoin would otherwise multiply without end.
        self.visits += 1
        if self.visits > MAX_VISITS or len(above) > MAX_DEPTH:
            self.gap("walk_limit", scope, container)
            return
        token, seen = None, set()
        while True:
            try:
                page = self.provider.page(container, token)
            except ContractError as error:
                self.gap("page_unreadable" if token else error.code, scope, container)
                return
            for item in page.items:
                self.entry(scope, container, item, above, route)
            if not page.complete:
                self.gap("pagination_lost", scope, container)
            if page.next_token is None:
                return
            if page.next_token in seen:
                self.gap("pagination_lost", scope, container)
                return
            seen.add(page.next_token)
            token = page.next_token

    def entry(
        self, scope: str, parent: str, item: Item, above: tuple[str, ...], route: str
    ) -> None:
        via, place = "direct", item.object
        route = _stricter(route, screen(item.name))  # A shortcut's own name counts too.
        if item.kind == "shortcut":
            try:
                if item.target is None:
                    raise ContractError("not_found")
                item, via = self.provider.item(item.target), "shortcut"
            except ContractError:
                self.gap("shortcut_broken", scope, place)
                return
            if item.kind == "shortcut":  # chains are reported, not chased
                self.gap("shortcut_chain", scope, place)
                return
        route = _stricter(route, screen(item.name))
        if item.kind == "folder":
            if route == "restricted":
                # Not even listed: the names inside belong to the evaluator as well.
                self.gap("restricted_folder", scope, place)
            elif item.object in above:
                self.gap("shortcut_loop", scope, place)
            else:
                self.folder(scope, item.object, (*above, item.object), route)
            return
        self.file(scope, parent, place, item, via, route)

    def file(self, scope: str, parent: str, place: str, item: Item, via: str, route: str) -> None:
        row: dict[str, Any] = {
            "scope": scope,
            "provider": self.provider.name,
            "parent": parent,
            "place": place,
            "object": item.object,
            "revision": item.revision,
            "media_type": item.media_type,
            "modified_at": item.modified_at,
            "visibility": item.visibility,
            "via": via,
            "access": "readable",
            "integrity": "not_checked",
            "permitted": self.permitted,
            "disposition": "catalogued",
            "asset": None,
            "export_of": None,
        }
        if route != "research":
            # Names route these, their own or a folder's above. Their content is never requested.
            row |= {"access": "not_requested", "disposition": route}
        elif item.kind == "native":
            row["asset"] = self.asset(
                stable_id("native", self.provider.name, item.object, item.revision),
                "native",
                None,
                None,
                item.media_type,
            )
            self.native[item.object] = item.revision
        else:
            self.read(scope, place, item, row)
        if item.export_of:
            source, revision = item.export_of
            row["export_of"] = {
                "asset": stable_id("native", self.provider.name, source, revision),
                "object": source,
                "revision": revision,
            }
        # One folder can be reached twice in a scope, and its name can differ. The stricter one holds.
        key = occurrence_id(row)
        known = self.occurrences.get(key)
        if known is None or known["disposition"] not in ("restricted", "transport"):
            self.occurrences[key] = row

    def settle(self) -> None:
        """Forget content that only an overruled visit saw."""
        rows = self.occurrences.values()
        used = {row["asset"] for row in rows}
        self.assets = {key: asset for key, asset in self.assets.items() if key in used}
        self.native = {
            row["object"]: row["revision"] for row in rows
            if row["asset"] and self.assets[row["asset"]]["kind"] == "native"
        }

    def read(self, scope: str, place: str, item: Item, row: dict[str, Any]) -> None:
        try:
            content = self.provider.read(item.object, item.revision)
        except ContractError as error:
            row |= {"access": "denied", "disposition": "pending"}
            self.gap(error.code, scope, place)
            return
        digest = sha256(content)
        if item.declared_digest:
            matches = item.declared_digest == digest
            row["integrity"] = "matches_declared" if matches else "mismatch"
            if not matches:
                row["disposition"] = "quarantined"
                self.gap("digest_mismatch", scope, place)
        row["asset"] = self.asset(
            f"bytes:{digest[7:]}", "bytes", digest, len(content), item.media_type
        )
        if item.media_type in ZIP_TYPES and row["asset"] not in self.expanded:
            self.expanded.add(row["asset"])
            try:
                self.assets[row["asset"]]["members"] = [
                    {**m, "asset": f"bytes:{m['digest'][7:]}" if m["digest"] else None}
                    for m in read_members(content)
                ]
            except ContractError as error:
                self.gap(error.code, scope, place)

    def asset(self, key: str, kind: str, digest: str | None, size: int | None, media: str) -> str:
        self.assets.setdefault(
            key,
            {"kind": kind, "digest": digest, "size": size, "media_type": media, "members": None},
        )
        return key

    def stale_exports(self) -> None:
        for row in self.occurrences.values():
            source = row["export_of"]
            if source is None:
                continue
            current = self.native.get(source["object"])
            if current is None:
                self.gap("export_source_not_seen", row["scope"], row["place"])
            elif current != source["revision"]:
                self.gap("stale_export", row["scope"], row["place"])


def walk(
    provider: Provider, scopes: dict[str, str], *, observed_at: str, permitted: Iterable[str] = ()
) -> dict[str, Any]:
    """Catalogue each named scope. `permitted` comes from a rights decision, else nothing."""
    run = _Walk(provider, permitted)
    for scope, root in sorted(scopes.items()):
        try:
            route = _stricter(screen(scope), screen(provider.item(root).name))
        except ContractError as error:  # Nothing below may be read without knowing its name.
            run.gap(error.code, scope, root)
            continue
        if route == "restricted":
            run.gap("restricted_folder", scope, root)
        else:
            run.folder(scope, root, (root,), route)
    run.settle()
    run.stale_exports()
    return {
        "schema_version": "1.0.0",
        "observed_at": observed_at,
        "scopes": sorted(scopes),
        "assets": [{"id": k, **run.assets[k]} for k in sorted(run.assets)],
        "occurrences": [{"id": k, **run.occurrences[k]} for k in sorted(run.occurrences)],
        "gaps": sorted(run.gaps, key=lambda g: (g["scope"], g["code"], g["where"])),
    }


def _by_asset(catalogue: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in catalogue["occurrences"]:
        if row["asset"]:
            out[row["asset"]].append(row)
    return out


def summary(catalogue: dict[str, Any]) -> dict[str, Any]:
    """Counts that can be published. No id, name, digest or location is copied."""
    places = _by_asset(catalogue)
    members = [m for a in catalogue["assets"] for m in a["members"] or ()]
    codes: dict[str, int] = defaultdict(int)
    for gap in catalogue["gaps"]:
        codes[gap["code"]] += 1
    states: dict[str, int] = defaultdict(int)
    for row in catalogue["occurrences"]:
        states[row["disposition"]] += 1
    return {
        "schema_version": "1.0.0",
        "observed_at": catalogue["observed_at"],
        "scopes": len(catalogue["scopes"]),
        "assets": len(catalogue["assets"]),
        "occurrences": len(catalogue["occurrences"]),
        "assets_in_several_places": sum(len(rows) > 1 for rows in places.values()),
        "assets_in_several_scopes": sum(
            len({r["scope"] for r in rows}) > 1 for rows in places.values()
        ),
        "archive_members": len(members),
        "members_also_stored_alone": sum(m["asset"] in places for m in members),
        "dispositions": [{"code": k, "count": v} for k, v in sorted(states.items())],
        "gaps": [{"code": k, "count": v} for k, v in sorted(codes.items())],
        "complete": not catalogue["gaps"],
        "limitations": [
            "A digest or CRC match shows equal bytes, not authorship, rights or truth.",
            "Counts cover only what was readable. Every gap means the true number may differ.",
        ],
    }


def blind_scopes(before: Iterable[str], new: dict[str, Any]) -> set[str]:
    """Scopes where something not seen now may still be there."""
    harmless = ("stale_export", "digest_mismatch")
    blind = {gap["scope"] for gap in new["gaps"] if gap["code"] not in harmless}
    return blind | (set(before) - set(new["scopes"]))


def compare(old: dict[str, Any], new: dict[str, Any]) -> dict[str, list[str]]:
    """Occurrence changes. Something unseen behind a gap is unknown, not removed."""
    before = {r["id"]: r for r in old["occurrences"]}
    after = {r["id"] for r in new["occurrences"]}
    blind = blind_scopes(old["scopes"], new)
    gone = before.keys() - after
    return {
        "added": sorted(after - before.keys()),
        "removed": sorted(k for k in gone if before[k]["scope"] not in blind),
        "unknown": sorted(k for k in gone if before[k]["scope"] in blind),
    }


def submissions(claims: dict[str, Iterable[str]]) -> dict[str, dict[str, Any]]:
    """Judge whether claimed submissions are independent, given {submission: asset ids}.

    Distinct bytes do not prove independence. The strongest result here is
    `distinct_content`; who wrote it needs separate evidence.
    """
    sets = {name: frozenset(assets) for name, assets in sorted(claims.items())}
    out: dict[str, dict[str, Any]] = {}
    for name, assets in sets.items():
        others = {o: a for o, a in sets.items() if o != name and a & assets}
        if not assets:
            status = "no_evidence"
        elif any(a == assets for a in others.values()):
            status = "same_submission"
        else:
            status = "overlapping" if others else "distinct_content"
        out[name] = {"status": status, "shares_with": sorted(others)}
    return out
