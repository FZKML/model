"""Compare only synthetic opaque memberships. The record contains no local identifiers or alias mappings."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
import re
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, payload_digest, seal, sha256

KIND = "experiment.overlap"
_OPAQUE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_FINDINGS = {"shared_member", "shared_source", "duplicate_row"}
_SPLITS = {"train": 1, "validation": 2, "test": 4}


@dataclass(frozen=True, repr=False)
class Member:
    row: str
    local_identity: str | None
    root: str | None
    observed_at: str


@dataclass(frozen=True, repr=False)
class Alias:
    site: str
    local_identity: str
    person: str


@dataclass(frozen=True)
class CellSnapshot:
    cell: str
    site: str
    split: str
    revision: str
    preprocessing: str
    window: tuple[str, str]
    members: Sequence[Member] = field(repr=False)


@dataclass(frozen=True)
class Membership:
    cells: Sequence[CellSnapshot] = field(repr=False)
    aliases: Sequence[Alias] = field(repr=False)
    observed_at: str
    expires_at: str
    withdrawn: bool = False


def _token(value: Any) -> bool:
    return isinstance(value, str) and _OPAQUE.fullmatch(value) is not None


def _time(value: Any) -> str | None:
    if isinstance(value, str):
        try:
            parse_time(value)
            return value
        except ContractError:
            pass
    return None


def member_digest(members: Sequence[Member]) -> str:
    """Commit a cell's multiset of synthetic rows, retaining duplicates in the input."""
    return sha256(canonical(sorted(
        [entry.row, entry.local_identity or "", entry.root or "", entry.observed_at] for entry in members
    )))


def alias_digest(aliases: Sequence[Alias]) -> str:
    """Commit the exact set of declared synthetic cross-site links."""
    return sha256(canonical(sorted([entry.site, entry.local_identity, entry.person] for entry in aliases)))


def assess(item: dict[str, Any], membership: Membership | None, *, at: str, policy_epoch: int = 0) -> Record:
    """Assess the current registration. A complete assessment does not confer authority."""
    from .registration import check

    check(item)
    parse_time(at)
    counts = len(item["cells"])
    expires = _time(membership.expires_at) if membership is not None else None
    if membership is None or "membership" not in item:
        reasons, checked = {"coverage_missing"}, 0
    elif membership.withdrawn is not False:
        reasons, checked = {"membership_withdrawn"}, 0
    elif not ((observed := _time(membership.observed_at)) and expires and observed <= at < expires):
        reasons, checked = {"membership_not_current"}, 0
    else:
        reasons, checked = _compare(item, membership)
    if reasons - _FINDINGS:
        status = "UNKNOWN"
    elif reasons & {"shared_member", "shared_source"}:
        status = "OVERLAP"
    elif "duplicate_row" in reasons:
        status = "DUPLICATE"
    else:
        status = "DISJOINT"
    return seal(
        kind=KIND, subject_id="synthetic:experiment-membership", purpose="synthetic_test",
        actor={"id": "producer:experiment-overlap", "role": "producer"}, policy_epoch=policy_epoch, created_at=at,
        outcome="NO_DECISION", reasons=sorted(reasons) or ["disjoint_in_declared_synthetic_scope"],
        invalidated_by=["membership_changed", "mapping_changed", "preprocessing_changed", "split_changed",
                        "withdrawn", "registration_superseded", "expired"],
        payload={"schema_version": "1.0.0", "synthetic": True, "authorizes_use": False,
                 "registration": payload_digest(item), "status": status, "reasons": sorted(reasons),
                 "expected_cells": counts, "checked_cells": checked, "expires_at": expires},
    )


def _compare(item: dict[str, Any], membership: Membership) -> tuple[set[str], int]:
    reasons: set[str] = set()
    plan, policy = item["population"], item["membership"]
    expected = {cell["id"]: cell for cell in item["cells"]}
    snapshots = {snapshot.cell: snapshot for snapshot in membership.cells}
    if len(membership.cells) != len(snapshots):
        reasons.add("snapshot_repeated")
    if snapshots.keys() != expected.keys() or plan["missing_sites"]:
        reasons.add("coverage_missing")

    aliases: dict[tuple[str, str], str] = {}
    same_site = set(plan["sites"])
    for link in membership.aliases:
        if link.site not in same_site or not _token(link.local_identity) or not _token(link.person):
            reasons.add("invalid_alias")
            continue
        key = (link.site, link.local_identity)
        if aliases.setdefault(key, link.person) != link.person:
            reasons.add("alias_conflict")
    if "invalid_alias" in reasons or alias_digest(membership.aliases) != policy["alias_map"]:
        reasons.add("alias_revision_mismatch")

    roots: dict[str, tuple[int, str]] = {}
    rows: dict[tuple[str, str], tuple[int, str, str]] = {}
    people: dict[str, str] = {}
    sites: dict[str, str] = {}
    timestamp = lru_cache(maxsize=256)(_time)
    checked = 0
    for name in sorted(expected.keys() & snapshots.keys()):
        cell, snapshot = expected[name], snapshots[name]
        window = plan["time"]["train" if cell["split"] == "train" else "test"]
        if (snapshot.site, snapshot.split, snapshot.window) != (cell["site"], cell["split"], (window["from"], window["until"])):
            reasons.add("snapshot_scope_mismatch")
            continue
        if (snapshot.revision, snapshot.preprocessing) != (policy["revision"], policy["preprocessing"]):
            reasons.add("snapshot_revision_mismatch")
            continue
        if len(snapshot.members) != cell["records"] or any(
            not _token(row.row) or (row.local_identity is not None and not _token(row.local_identity))
            or (row.root is not None and not _token(row.root))
            or not isinstance(row.observed_at, str) or timestamp(row.observed_at) is None
            for row in snapshot.members
        ) or member_digest(snapshot.members) != cell["members"]:
            reasons.add("membership_commitment_mismatch")
            continue
        checked += 1
        split, site = cell["split"], cell["site"]
        mask = _SPLITS[split]
        if plan["split_unit"] == "site" and sites.setdefault(site, split) != split:
            reasons.add("shared_member")
        for row in snapshot.members:
            if not window["from"] <= row.observed_at < window["until"] or row.observed_at > membership.observed_at:
                reasons.add("member_outside_window")
                continue
            person = aliases.get((site, row.local_identity)) if row.local_identity else None
            if person is None or row.root is None:
                reasons.add("identity_unresolved" if person is None else "lineage_missing")
                continue
            if people.setdefault(person, split) != split:
                reasons.add("shared_member")
            seen, original_person = roots.get(row.root, (0, person))
            _duplicates(reasons, seen, mask)
            if original_person != person:
                reasons.add("lineage_conflict")
            roots[row.root] = (seen | mask, original_person)
            key = (site, row.row)
            seen, original_root, original_person = rows.get(key, (0, row.root, person))
            _duplicates(reasons, seen, mask)
            if (original_root, original_person) != (row.root, person):
                reasons.add("lineage_conflict")
            rows[key] = (seen | mask, original_root, original_person)
    return reasons, checked


def _duplicates(reasons: set[str], previous: int, current: int) -> None:
    if previous & current:
        reasons.add("duplicate_row")
    if previous & ~current:
        reasons.add("shared_source")
