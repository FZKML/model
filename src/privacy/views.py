"""Who sees what: completeness of the observer table, coalitions and unprotected views."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

Case = dict[str, Any]
Finding = tuple[str, str]

REQUIRED_ROLES = (
    "client", "coordinator", "coalition", "recipient", "operator", "network", "logging", "reviewer",
)
# From least to most exposed.
_EXPOSURE = (
    "not_visible", "post_processing", "computationally_hidden", "accounted_release",
    "explicitly_unprotected", "unknown",
)
OPEN = ("explicitly_unprotected", "unknown")


def _repeated(values: list[Any]) -> list[Any]:
    return sorted(value for value, times in Counter(values).items() if times > 1)


def everyone_in(case: Case, observer: str) -> set[str]:
    """The observer, its members, their members and so on."""
    members = {item["id"]: item["members"] for item in case["observers"]}
    found, waiting = set(), [observer]
    while waiting:
        key = waiting.pop()
        if key not in found:
            found.add(key)
            waiting += members.get(key, [])
    return found


def structure(case: Case) -> Iterator[Finding]:
    """Names that do not resolve, or resolve twice. Nothing else can be trusted until these pass."""
    observers = {item["id"] for item in case["observers"]}
    items = {item["id"] for item in case["items"]}
    for field in ("observers", "items", "rounds", "reservations", "releases"):
        for key in _repeated([entry["id"] for entry in case[field]]):
            yield "duplicate_id", key
    for observer, _ in _repeated([(v["observer"], v["item"]) for v in case["views"]]):
        yield "duplicate_view", observer
    named = [
        *((v["observer"], v["item"]) for v in case["views"]),
        *((o["observer"], o["item"]) for o in case["observations"]),
        *((a, r["item"]) for r in case["releases"] for a in r["audience"]),
        *((c, None) for c in (*case["claim"]["observers"], *case["claim"]["audience"])),
        *((m, None) for o in case["observers"] for m in o["members"]),
    ]
    mechanism = case["claim"]["mechanism"]
    if mechanism:
        named.append((mechanism["noise"]["added_by"], None))
        named += [(seen, None) for seen in mechanism["abort"]["visible_to"]]
    named += [
        (None, i["reconstructed_from"]["item"]) for i in case["items"] if i["reconstructed_from"]
    ]
    for observer, item in named:
        if observer is not None and observer not in observers:
            yield "unknown_observer", observer
        if item is not None and item not in items:
            yield "unknown_item", item
    for observer in case["observers"]:
        coalition = observer["role"] == "coalition"
        if coalition != (len(observer["members"]) >= 2):
            yield "coalition_members", observer["id"]
        if any(observer["id"] in everyone_in(case, member) for member in observer["members"]):
            yield "coalition_contains_itself", observer["id"]


def coverage(case: Case) -> Iterator[Finding]:
    """Every required kind of observer, and every pair of observer and item, must be stated."""
    present = {item["role"] for item in case["observers"]}
    for role in REQUIRED_ROLES:
        if role not in present:
            yield "missing_observer_class", role
    stated = {(view["observer"], view["item"]) for view in case["views"]}
    for observer in case["observers"]:
        for item in case["items"]:
            if (observer["id"], item["id"]) not in stated:
                yield "unclassified_view", f"{observer['id']}/{item['id']}"


def consistency(case: Case) -> Iterator[Finding]:
    """A coalition sees at least what its members see, plus what their shares reconstruct."""
    views = {(view["observer"], view["item"]): view for view in case["views"]}
    for observer in case["observers"]:
        members = everyone_in(case, observer["id"])
        for item in case["items"]:
            own = views.get((observer["id"], item["id"]))
            if own is None:
                continue
            if own["treatment"] == "accounted_release" and item["class"] != "release":
                yield "release_class_mismatch", f"{observer['id']}/{item['id']}"
            if own["treatment"] == "post_processing" and item["class"] == "clean":
                # The clean aggregate exists before noise. Post-processing covers a downstream view.
                yield "view_contradicts_itself", f"{observer['id']}/{item['id']}"
            pooled = [views[m, item["id"]] for m in members if (m, item["id"]) in views]
            worst = max(_EXPOSURE.index(view["treatment"]) for view in (*pooled, own))
            if _EXPOSURE.index(own["treatment"]) < worst:
                yield "coalition_view_understated", f"{observer['id']}/{item['id']}"
            origin = item["reconstructed_from"]
            if origin:
                held = {
                    share
                    for member in members
                    if (member, origin["item"]) in views
                    for share in views[member, origin["item"]]["shares"]
                }
                fine = OPEN + (("accounted_release",) if item["class"] == "release" else ())
                if len(held) >= origin["threshold"] and own["treatment"] not in fine:
                    yield "threshold_reached", f"{observer['id']}/{item['id']}"
            if own["shares"] and own["treatment"] == "not_visible":
                yield "view_contradicts_itself", f"{observer['id']}/{item['id']}"


def exposed(case: Case) -> dict[str, list[str]]:
    """Items each observer sees with no protection, or with nobody knowing."""
    result: dict[str, list[str]] = {item["id"]: [] for item in case["observers"]}
    for view in case["views"]:
        if view["treatment"] in OPEN:
            result[view["observer"]].append(view["item"])
    return {key: sorted(value) for key, value in result.items()}
