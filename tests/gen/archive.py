"""Synthetic catalogue and its public summary (#7)."""

from archive_support import SCOPES, example
from support import ACTOR, NOW, copy, encode, reseal

from archive import summary, walk
from fzkml_common import seal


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


def build() -> dict[str, bytes]:
    catalogue = walk(example(), SCOPES, observed_at=NOW)
    public = _record("archive.summary", summary(catalogue))
    leak = copy(public)
    leak["payload"]["names"] = ["Plan"]
    return {
        "valid/catalogue.json": encode(_record("archive.catalogue", catalogue)),
        "valid/summary.json": encode(public),
        "invalid/unknown_field--summary-with-names.json": encode(reseal(leak)),
    }
