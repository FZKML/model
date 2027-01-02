"""Rehearse the Drive v3 metadata boundary with caller-provided synthetic responses."""

import re
from collections.abc import Callable, Mapping
from typing import Any

from fzkml_common import ContractError, parse_time

from .catalogue import ArchiveUse, Item, Page, walk

_GOOGLE = "application/vnd.google-apps."
_ID = re.compile(r"synthetic:[A-Za-z0-9_-]{1,80}")
_REVISION = re.compile(r"[1-9][0-9]{0,29}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_PAGE = 1000
_MAX_BYTES = 32 << 20


def _named(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ContractError("drive_replay_identity")
    return value


def _project(record: Mapping[str, Any]) -> Item:
    if not isinstance(record, Mapping):
        raise ContractError("drive_replay_metadata")
    key = _named(record.get("id"))
    name, mime, revision, modified = (record.get(field) for field in ("name", "mimeType", "version", "modifiedTime"))
    if (not all(isinstance(value, str) and 0 < len(value) <= 1024 for value in (name, mime, revision, modified))
            or not _REVISION.fullmatch(revision) or record.get("trashed", False) is not False):
        raise ContractError("drive_replay_metadata")
    if modified.endswith(".000Z"):
        modified = modified[:-5] + "Z"
    parse_time(modified)
    if mime == _GOOGLE + "folder":
        kind = "folder"
    elif mime == _GOOGLE + "shortcut":
        kind = "shortcut"
    else:
        kind = "native" if mime.startswith(_GOOGLE) else "file"
    target = None
    if kind == "shortcut":
        details = record.get("shortcutDetails")
        if not isinstance(details, Mapping):
            raise ContractError("drive_replay_metadata")
        target = _named(details.get("targetId"))
    checksum = record.get("sha256Checksum")
    if checksum is not None and (not isinstance(checksum, str) or not _DIGEST.fullmatch(checksum) or kind != "file"):
        raise ContractError("drive_replay_metadata")
    return Item(key, name, kind, revision, mime, modified, target=target,
                declared_digest=None if checksum is None else f"sha256:{checksum}")


class _RecordedDrive:
    name = "synthetic_drive"

    def __init__(self, metadata, listings, blobs) -> None:
        self.metadata, self.listings, self.blobs = metadata, listings, blobs

    def item(self, object: str) -> Item:
        if _named(object) not in self.metadata:
            raise ContractError("not_found")
        return _project(self.metadata[object])

    def page(self, container: str, token: str | None) -> Page:
        response = self.listings.get((_named(container), token))
        if response is None:
            raise ContractError("not_found")
        if not isinstance(response, Mapping):
            raise ContractError("drive_replay_metadata")
        rows, following = response.get("files"), response.get("nextPageToken")
        incomplete = response.get("incompleteSearch", False)
        if (not isinstance(rows, (tuple, list)) or len(rows) > _MAX_PAGE or type(incomplete) is not bool
                or (following is not None and (not isinstance(following, str) or not 0 < len(following) <= 1024))):
            raise ContractError("drive_replay_metadata")
        items = []
        for row in rows:
            item = _project(row)
            parents = row.get("parents")
            if not isinstance(parents, (tuple, list)) or not 0 < len(parents) <= 100 or container not in parents:
                raise ContractError("drive_replay_parent")
            items.append(item)
        return Page(tuple(items), following, not incomplete)

    def read(self, object: str, revision: str) -> bytes:
        value = self.blobs.get((_named(object), revision))
        if value is None:
            raise ContractError("not_found")
        if not isinstance(value, bytes) or len(value) > _MAX_BYTES:
            raise ContractError("drive_replay_content")
        return value


def rehearse_drive(
    scopes: dict[str, str], *,
    metadata: Mapping[str, Mapping[str, Any]],
    listings: Mapping[tuple[str, str | None], Mapping[str, Any]],
    blobs: Mapping[tuple[str, str], bytes],
    authorize: Callable[[ArchiveUse], bool],
    observed_at: str,
) -> dict[str, Any]:
    """Run the existing rights-checked walk on recorded pages and exact file revisions."""
    for key in scopes.values():
        _named(key)
    if not callable(authorize):
        raise ContractError("access_denied")
    parse_time(observed_at)
    return walk(_RecordedDrive(metadata, listings, blobs), scopes, observed_at=observed_at, authorize=authorize)
