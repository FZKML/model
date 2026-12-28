"""What the archive still holds: whether known content is there, and where the same content is stored twice."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from fzkml_common import ContractError, Record, parse_time, verify

MAX_AGE = timedelta(days=7)


def _inventory(inventory: Record) -> dict[str, Any]:
    verify(inventory)
    if inventory["envelope"]["kind"] != "archive.inventory":
        raise ContractError("wrong_record_kind")
    body: dict[str, Any] = inventory["payload"]
    return body


def holdings(inventory: Record, digests: Iterable[str], now: str, max_age: timedelta = MAX_AGE) -> dict[str, str]:
    """Say for each content digest whether the last look found it. The source report of #3 takes these as ``seen``.

    ``present`` needs one readable place whose content was not in doubt. ``missing`` needs a complete inventory: as
    long as anything was out of sight, content nobody saw is ``not_checked``. An old inventory knows nothing.
    """
    body = _inventory(inventory)
    age = parse_time(now) - parse_time(body["observed_at"])
    if age < timedelta(0):
        raise ContractError("inventory_from_the_future")
    found: dict[str, set[str]] = defaultdict(set)
    for place in body["places"]:
        if place["asset"]:
            doubted = place["state"] == "present" and place["disposition"] == "quarantined"
            found[place["asset"]].add("quarantined" if doubted else place["state"])
    result = {}
    for digest in sorted(set(digests)):
        states = found.get(f"bytes:{digest.removeprefix('sha256:')}", set())
        if age > max_age:
            result[digest] = "not_checked"
        elif "present" in states:
            result[digest] = "present"
        elif "inaccessible" in states:
            result[digest] = "unreadable"
        elif "quarantined" in states:
            result[digest] = "changed"  # These bytes are there, but the provider declared others.
        else:
            result[digest] = "missing" if body["complete"] else "not_checked"
    return result


def duplicates(catalogue: Record) -> dict[str, dict[str, list[str]]]:
    """Private: content stored more than once, by asset. Nothing here says which copy is the original.

    ``objects`` are the files with these bytes, ``inside`` the archives that hold it as a member. Two native
    documents never match, because their asset is the revision and not its bytes.
    """
    verify(catalogue)
    if catalogue["envelope"]["kind"] != "archive.catalogue":
        raise ContractError("wrong_record_kind")
    body = catalogue["payload"]
    places: dict[str, set[str]] = defaultdict(set)
    inside: dict[str, set[str]] = defaultdict(set)
    for row in body["occurrences"]:
        # The same file reached through a shortcut is one copy, not two.
        if row["asset"]:
            places[row["asset"]].add(f"{row['provider']}:{row['object']}")
    for asset in body["assets"]:
        for member in asset["members"] or ():
            if member["asset"]:
                inside[member["asset"]].add(asset["id"])
    return {
        key: {"objects": sorted(places[key]), "inside": sorted(inside[key])}
        for key in sorted(places.keys() | inside.keys())
        if len(places[key]) + len(inside[key]) > 1
    }
