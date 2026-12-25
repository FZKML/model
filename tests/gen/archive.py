"""Synthetic catalogue and its public summary (#7)."""

from archive_support import SCOPES, example
from support import ACTOR, NOW, copy, encode, reseal

from archive import Inventory, Journal, summary, walk
from fzkml_common import Ledger, seal


def _record(kind: str, payload: dict) -> dict:
    return seal(
        kind=kind,
        subject_id="synthetic:" + kind,
        payload=payload,
        purpose="indexing",
        actor=ACTOR,
        policy_epoch=0,
        created_at=NOW,
        invalidated_by=["permission_changed", "provider_revision_changed"],
    )


def _history(catalogue: dict) -> tuple[dict, dict]:
    """An inventory after a second look, at a folder that lost one item, and the receipt of that look."""
    ledger = Ledger()
    inventory = Inventory(ledger)
    inventory.advance(_record("archive.catalogue", catalogue), NOW)
    provider = example()
    provider.folders["root-os"].pop()
    journal = Journal(provider, ":memory:", "synthetic")
    later = "2030-02-01T00:00:00Z"
    second = walk(journal, SCOPES, observed_at=later)
    record = inventory.advance(_record("archive.catalogue", second), later)
    receipt = _record("archive.listing", journal.receipt(second))
    journal.close()
    ledger.close()
    return record, receipt


def build() -> dict[str, bytes]:
    catalogue = walk(example(), SCOPES, observed_at=NOW)
    public = _record("archive.summary", summary(catalogue))
    leak = copy(public)
    leak["payload"]["names"] = ["Plan"]
    inventory, listing = _history(catalogue)
    invented = copy(inventory)
    invented["payload"]["changes"][0]["code"] = "approved"
    return {
        "valid/inventory.json": encode(inventory),
        "valid/listing.json": encode(listing),
        "invalid/schema_violation--unknown-change.json": encode(reseal(invented)),
        "valid/catalogue.json": encode(_record("archive.catalogue", catalogue)),
        "valid/summary.json": encode(public),
        "invalid/unknown_field--summary-with-names.json": encode(reseal(leak)),
    }
