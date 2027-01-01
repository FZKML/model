"""Decide which items may train and which may test, from metadata alone. No item's text enters or leaves."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from hashlib import sha256
from typing import Any

from fzkml_common import ContractError, canonical, parse_time
from fzkml_common import sha256 as digest

from .study import DOMAINS

_SPAN = 5  # Words in one mark.
_KEPT = 128  # Marks in a sketch.
_ALIKE_PERCENT = 40
_VALIDATION = 10  # One group in this many validates.
_FEWEST = 4  # A sketch with fewer marks is too short to compare.
_FIELDS = {
    "id", "domain", "kind", "source", "revision", "content_sha256", "sketch", "observed_at", "derived_from",
    "disclosure", "rights", "reviewer", "exposed", "withdrawn",
}
Item = Mapping[str, Any]


def sketch(text: str) -> list[str]:
    """The smallest hashes of the five-word spans of a text. Whoever holds the text makes this, and shares only this.

    Short or guessable texts can be found again by trial, so treat a sketch as confidential when its text is.
    """
    # Not the evaluator's own comparison: nothing here may reach the package that holds the answers.
    found = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())
    spans = {" ".join(found[at:at + _SPAN]) for at in range(max(1, len(found) - _SPAN + 1))} - {""}
    return sorted(sha256(span.encode()).hexdigest()[:16] for span in spans)[:_KEPT]


def alike(left: Sequence[str], right: Sequence[str]) -> bool:
    """Whether most of the shorter text is in the other one, as far as both sketches reach."""
    if min(len(left), len(right)) < _FEWEST:
        return False
    # Beyond the last mark of a full sketch nothing is known, so compare only up to there.
    reach = min(side[-1] if len(side) >= _KEPT else "g" for side in (left, right))
    a, b = ({mark for mark in side if mark <= reach} for side in (left, right))
    return bool(a & b) and 100 * len(a & b) >= _ALIKE_PERCENT * min(len(a), len(b))


def compile_split(
    items: Iterable[Item], *, exposed: Iterable[Sequence[str]], cutoff: str, now: str, until: str, seed: int,
    families: Mapping[str, str] | None = None, source_artifacts: Mapping[str, str] | None = None,
    exposed_digests: Iterable[str] = (),
) -> dict[str, Any]:
    """Put every item in one part, or say why it is left out. The order of the items does not matter.

    Items that share a source, content, an ancestor or most of their words form one group, and a group is never divided.
    Groups from before ``cutoff`` train or validate. Later ones test. ``until`` is when the study ends, and rights have
    to last that long. ``exposed`` holds sketches of tasks whose answers are public.
    """
    rows = {}
    for item in items:
        if set(item) != _FIELDS or item["domain"] not in DOMAINS or item["kind"] not in ("code", "data"):
            raise ContractError("invalid_item")
        if item["id"] in rows:
            raise ContractError("item_repeated")
        if list(item["sketch"]) != sorted(set(item["sketch"]))[:_KEPT]:
            raise ContractError("invalid_sketch")
        rows[item["id"]] = item
    if not rows:
        raise ContractError("no_items")
    if not parse_time(now) < parse_time(until):
        raise ContractError("invalid_window")
    if families is not None and set(families) != rows.keys():
        raise ContractError("family_coverage_missing")
    if source_artifacts is not None and (families is None or set(source_artifacts) != rows.keys()):
        raise ContractError("source_coverage_missing")
    public = [list(marks) for marks in exposed]
    public_digests = set(exposed_digests)
    reasons = {name: _reasons(item, rows, public, now, until) for name, item in rows.items()}
    for name, item in rows.items():
        if item["content_sha256"] in public_digests:
            reasons[name].add("exposed_task")
    parts: dict[str, list[str]] = {"train": [], "validation": [], "test": []}
    line = parse_time(cutoff)
    # Items that are left out still tie groups together: a copy of a test item is a leak in any case.
    for group in _groups(rows, families, source_artifacts):
        if families is not None and any("exposed_task" in reasons[name] for name in group):
            for name in group:
                reasons[name].add("exposed_task")
        late = {parse_time(rows[name]["observed_at"]) >= line for name in group}
        if len(late) == 2:
            for name in group:
                reasons[name].add("spans_the_cutoff")
            continue
        mark = int(sha256(f"{seed}:{min(group)}".encode()).hexdigest(), 16)
        part = "test" if late == {True} else "validation" if mark % _VALIDATION == 0 else "train"
        parts[part] += [name for name in group if not reasons[name]]
    return {
        "schema_version": "1.0.0" if families is None else "1.1.0",
        "items_sha256": digest(canonical([_plain(rows[name]) for name in sorted(rows)])),
        "cutoff": cutoff, "decided_at": now, "until": until, "seed": seed,
        **{part: sorted(names) for part, names in parts.items()},
        "excluded": [{"id": name, "reasons": sorted(found)} for name, found in sorted(reasons.items()) if found],
        # Only the evaluator may compare with held tasks, inside custody.
        "custody_check": "NOT_OBTAINED",
        **({"families": [{"item": name, "family": families[name], "source_artifact": (source_artifacts or {}).get(name)}
                         for name in sorted(families)],
            "exposure_snapshot": digest(canonical([sorted(public_digests), sorted(public)]))} if families is not None else {}),
    }


def _plain(item: Item) -> dict[str, Any]:
    return {**item, "sketch": list(item["sketch"]), "derived_from": sorted(item["derived_from"])}


def _reasons(item: Item, rows: Mapping[str, Item], public: list[list[str]], now: str, until: str) -> set[str]:
    found = set()
    family = _ancestors(item, rows)
    if None in family:
        found.add("ancestor_unknown")
    if item["withdrawn"]:
        found.add("withdrawn")
    if any(other["withdrawn"] for other in family if other is not None):
        found.add("ancestor_withdrawn")
    if item["disclosure"] != "complete":
        found.add("provenance_unknown")
    # Rights to a derived item need rights to everything it was made from.
    for one in (item, *(other for other in family if other is not None)):
        rights = one["rights"]
        if rights is None or rights["operation"] != "fine_tuning" or rights["artifact_digest"] != one["content_sha256"]:
            found.add("rights_missing")
        elif parse_time(rights["expires_at"]) <= parse_time(until):
            found.add("rights_too_short")
    if item["reviewer"] is None:
        found.add("reviewer_missing")
    if parse_time(item["observed_at"]) > parse_time(now):
        found.add("from_the_future")
    if item["exposed"] or any(alike(item["sketch"], marks) for marks in public):
        found.add("exposed_task")
    if len(item["sketch"]) < _FEWEST:
        found.add("too_short_to_compare")
    return found


def _ancestors(item: Item, rows: Mapping[str, Item]) -> list[Item | None]:
    """Everything the item was made from. None stands for one that nobody described."""
    found: list[Item | None] = []
    seen = {item["id"]}
    todo = list(item["derived_from"])
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            other = rows.get(name)
            found.append(other)
            todo += other["derived_from"] if other else ()
    return found


def _groups(rows: Mapping[str, Item], *groupings: Mapping[str, str] | None) -> list[list[str]]:
    above = {name: name for name in rows}

    def top(name: str) -> str:
        while above[name] != name:
            above[name] = above[above[name]]
            name = above[name]
        return name

    def tie(names: Sequence[str]) -> None:
        for name in names[1:]:
            above[top(name)] = top(names[0])

    keys: tuple[Callable[[Item], Any], ...] = (lambda item: item["source"], lambda item: item["content_sha256"])
    for key in keys:
        same = defaultdict(list)
        for name, item in rows.items():
            same[key(item)].append(name)
        for names in same.values():
            tie(names)
    for grouping in groupings:
        if grouping is not None:
            related = defaultdict(list)
            for name, label in grouping.items():
                related[label].append(name)
            for names in related.values():
                tie(names)
    for name, item in rows.items():
        # Two items made from the same unknown one belong together too.
        for parent in item["derived_from"]:
            above.setdefault(parent, parent)
            tie([parent, name])
    # Only items with a mark in common can be alike.
    holders = defaultdict(list)
    for name in sorted(rows):
        close = {other for mark in rows[name]["sketch"] for other in holders[mark]}
        for other in sorted(close):
            if top(name) != top(other) and alike(rows[name]["sketch"], rows[other]["sketch"]):
                tie([name, other])
        for mark in rows[name]["sketch"]:
            holders[mark].append(name)
    groups = defaultdict(list)
    for name in sorted(rows):
        groups[top(name)].append(name)
    return sorted(groups.values())


def invalidated(withdrawn: Iterable[str], items: Iterable[Item], adapters: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """What falls with these items: everything made from them, each adapter that saw one, and adapters built on those.

    ``adapters`` maps a name to ``{items, parent}``, with a parent adapter or None. A trained adapter cannot forget, so
    the only way back is the frozen baseline.
    """
    rows = {item["id"]: item for item in items}
    gone = set(withdrawn)
    if not gone <= set(rows):
        raise ContractError("unknown_item")
    fallen = gone | {
        name for name, item in rows.items() if any(other is not None and other["id"] in gone for other in _ancestors(item, rows))
    }
    lost = {name for name, made in adapters.items() if not set(made["items"]) <= set(rows) - fallen}
    while more := {name for name, made in adapters.items() if made["parent"] in lost or (
        made["parent"] is not None and made["parent"] not in adapters
    )} - lost:
        lost |= more
    return {"items": sorted(fallen), "adapters": sorted(lost), "route": "frozen_baseline" if lost else "unchanged"}
