"""Compare what an earlier audit reported with what can be checked now."""

from collections.abc import Iterable
from typing import Any


def assess(reported: dict[str, int], observed: dict[str, int | None]) -> list[dict[str, Any]]:
    """One row per count. Unreachable evidence is never reported as zero.

    `observed` holds None, or nothing, where the source could not be read.
    """
    rows = []
    for name in sorted(reported.keys() | observed.keys()):
        said, seen = reported.get(name), observed.get(name)
        if seen is None:
            status = "missing_evidence"
        elif said is None:
            status = "not_in_baseline"
        else:
            status = "confirmed" if said == seen else "contradicted"
        rows.append({"item": name, "reported": said, "observed": seen, "status": status})
    return rows


def resolve_label(
    label: str, namespace: str, sightings: Iterable[dict[str, str]]
) -> dict[str, Any]:
    """Decide whether sightings of a short historical label identify its original.

    A sighting is {namespace, label, revision, digest}. The label alone proves
    nothing: only one immutable original inside the same namespace resolves it.
    """
    rows = [s for s in sightings if s["label"] == label]
    own = {
        (s["revision"], s["digest"])
        for s in rows
        if s["namespace"] == namespace and s.get("revision") and s.get("digest")
    }
    foreign = sorted({s["namespace"] for s in rows if s["namespace"] != namespace})
    if len(own) == 1:
        status, original = "resolved", dict(zip(("revision", "digest"), own.pop(), strict=True))
    else:
        status, original = ("conflicting" if own else "unresolved"), None
    return {"label": label, "status": status, "original": original, "unrelated_namespaces": foreign}
