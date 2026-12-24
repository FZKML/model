"""Bounded ZIP listing. Members are hashed in memory and never written to disk.

This bounds size and refuses ambiguous listings. It is not isolation: archives
from outside belong in the disposable worker of #12.
"""

import io
import zipfile
import zlib
from typing import Any

from fzkml_common import ContractError, sha256
from recovery import screen

MAX_MEMBERS = 10_000
MAX_TOTAL = 512 << 20
MAX_RATIO = 200


def _unsafe(names: list[str]) -> bool:
    # A minimal local rule. source_identity.check_members (#8) is stricter and
    # should replace it when both are merged.
    folded = [name.casefold() for name in names]
    return len(set(folded)) != len(folded) or any(
        name.startswith("/")
        or "\\" in name
        or "\0" in name
        or ":" in name
        or any(part in ("", ".", "..") for part in name.split("/"))
        for name in names
    )


def read_members(content: bytes) -> list[dict[str, Any]]:
    """Digest every regular member, or refuse the archive as a whole.

    Members with evaluator-only names are listed as restricted and not opened.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
        entries = [info for info in archive.infolist() if not info.is_dir()]
        if len(entries) > MAX_MEMBERS:
            raise ContractError("archive_limit", "members")
        if _unsafe([info.filename for info in entries]):
            raise ContractError("ambiguous_path")
        rows, total = [], 0
        for info in sorted(entries, key=lambda item: item.filename):
            row = {"path": info.filename, "digest": None, "size": None, "status": "restricted"}
            if screen(info.filename) != "restricted":
                if info.flag_bits & 1:
                    raise ContractError("archive_encrypted")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ContractError("archive_link")
                data = _read(archive, info, MAX_TOTAL - total)
                total += len(data)
                row |= {"digest": sha256(data), "size": len(data), "status": "read"}
            rows.append(row)
        return rows
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        NotImplementedError,
        OSError,
        ValueError,
    ) as e:
        if isinstance(e, ContractError):
            raise
        raise ContractError("archive_unreadable") from None


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, room: int) -> bytes:
    """Count produced bytes: the size an archive declares can be false."""
    limit = min(room, max(1 << 20, info.compress_size * MAX_RATIO))
    with archive.open(info) as stream:
        data = stream.read(limit + 1)
        if len(data) > limit or stream.read(1):
            raise ContractError("archive_limit", "size")
    return data
