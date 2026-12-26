"""Remember every place between walks, so that a loss, a move and a return stay visible.

A catalogue is one look. The inventory is the chain of looks: each revision names the catalogue it took
in and what changed. Something that disappears keeps its row, with the last thing known about it.
"""

from collections import defaultdict
from typing import Any

from fzkml_common import ContractError, Ledger, Record, reference, seal, verify

from .catalogue import blind_scopes, stable_id
from .lineage import check_lineage

INVENTORY = "archive.inventory"
_WHERE = ("scope", "provider", "parent", "place")
_KNOWN = ("object", "revision", "asset", "disposition", "visibility")

Place = dict[str, Any]


class Inventory:
    """Private: it holds provider object ids. Keep the ledger file out of Git."""

    def __init__(self, ledger: Ledger, name: str = "archive") -> None:
        self.ledger = ledger
        self.subject = f"archive:inventory:{name}"

    @property
    def head(self) -> Record | None:
        return self.ledger.head(INVENTORY, self.subject)

    def advance(self, catalogue: Record, now: str) -> Record:
        """Take in one catalogue. Repeating it changes nothing, and an older one is refused."""
        verify(catalogue)
        if catalogue["envelope"]["kind"] != "archive.catalogue":
            raise ContractError("wrong_record_kind")
        body, digest = catalogue["payload"], catalogue["envelope"]["digest"]
        if check_lineage(body):
            raise ContractError("lineage_invalid")
        with self.ledger.transaction():
            head = self.head
            if head and head["payload"]["catalogue"] == digest:
                return head
            if head and body["observed_at"] <= head["payload"]["observed_at"]:
                raise ContractError("stale_catalogue")
            places, changes = _next(head["payload"] if head else None, body)
            scopes = {*body["scopes"], *(head["payload"]["scopes"] if head else ())}
            record = seal(
                kind=INVENTORY, subject_id=self.subject, purpose="indexing",
                payload={
                    "schema_version": "1.0.0", "catalogue": digest, "observed_at": body["observed_at"],
                    "scopes": sorted(scopes),
                    "complete": not body["gaps"] and scopes <= set(body["scopes"]), "places": places, "changes": changes,
                },
                actor={"id": "acquisition:archive", "role": "inventory"}, policy_epoch=self.ledger.epoch,
                created_at=now, inputs=[reference("catalogue", catalogue)], previous=head,
                invalidated_by=["permission_changed", "provider_revision_changed"],
            )
            self.ledger.append(record)
        return record


def change_counts(inventory: Record) -> dict[str, int]:
    """Counts by code, without any id."""
    codes = [change["code"] for change in inventory["payload"]["changes"]]
    return {code: codes.count(code) for code in sorted(set(codes))}


def _next(
    previous: dict[str, Any] | None, catalogue: dict[str, Any]
) -> tuple[list[Place], list[dict[str, str | None]]]:
    now = catalogue["observed_at"]
    before = {place["id"]: place for place in previous["places"]} if previous else {}
    blind = blind_scopes(previous["scopes"] if previous else [], catalogue)
    after: dict[str, Place] = {}
    changes: list[tuple[str, str, str | None]] = []
    seen = {stable_id("place", *(row[k] for k in _WHERE)): row for row in catalogue["occurrences"]}

    # What is gone from where it was. Something out of sight is unknown, never removed.
    gone: dict[tuple[str, str], list[Place]] = defaultdict(list)
    for key, old in sorted(before.items()):
        if key in seen:
            continue
        if old["state"] == "removed" or old["scope"] not in blind:
            gone[old["provider"], old["place"]].append(old)
        else:
            after[key] = {**old, "state": "unknown"}
            if old["state"] != "unknown":
                changes.append(("unknown", key, None))

    for key, row in sorted(seen.items()):
        old, was = before.get(key), None
        elsewhere = gone[row["provider"], row["place"]]
        if old is None and elsewhere:
            # Prefer something that left just now over something removed long ago.
            old = min(elsewhere, key=lambda place: (place["state"] == "removed", place["id"]))
            elsewhere.remove(old)
            was = old["id"]
            if old["state"] != "removed":
                changes.append(("moved", key, was))
        new = {
            "id": key, **{k: row[k] for k in (*_WHERE, *_KNOWN)},
            "state": "inaccessible" if row["access"] == "denied" else "present", "last_seen": now,
        }
        if old is None:
            changes.append(("added", key, None))
        else:
            changes += [(code, key, was) for code in _differences(old, new)]
            if new["state"] == "inaccessible" and _same_revision(old, new):
                new["asset"] = old["asset"]  # Still the last thing known, to compare with later.
        after[key] = new

    for old in (item for left in gone.values() for item in left):
        after[old["id"]] = {**old, "state": "removed"}
        if old["state"] != "removed":
            changes.append(("removed", old["id"], None))
    return (
        [after[key] for key in sorted(after)],
        [{"code": code, "place": key, "was": was} for code, key, was in sorted(changes, key=str)],
    )


def _same_revision(old: Place, new: Place) -> bool:
    return bool((old["object"], old["revision"]) == (new["object"], new["revision"]))


def _differences(old: Place, new: Place) -> list[str]:
    found = []
    if old["state"] == "removed":
        found.append("returned")
    elif old["state"] == "unknown":
        found.append("seen_again")
    if new["state"] == "inaccessible" and old["state"] != "inaccessible":
        found.append("inaccessible")
    elif old["state"] == "inaccessible" and new["state"] == "present":
        found.append("accessible_again")
    both = old["asset"] is not None and new["asset"] is not None
    if old["object"] != new["object"]:
        found.append("retargeted")
    elif old["revision"] != new["revision"]:
        found.append("revised_same_content" if both and old["asset"] == new["asset"] else "revised")
    elif both and old["asset"] != new["asset"]:
        found.append("changed_without_revision")
    if old["visibility"] != new["visibility"]:
        found.append("visibility_changed")
    if {old["disposition"], new["disposition"]} & {"restricted", "transport"} and (
        old["disposition"] != new["disposition"]
    ):
        found.append("rerouted")
    return found
