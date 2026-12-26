"""A synthetic artifact, its receipt, and the record of processing it (#26)."""

import io
import zipfile
from typing import Any

from ci_collector.evidence import process
from fzkml_common import Record, sha256
from support import copy, encode, reseal

from .ci_event import CPU
from .ci_receipt import AFTER, World

SECRET = "correct-horse-battery"  # invented, and of no known credential shape
FILES = {"logs/build.txt": f"start\nkey {SECRET} used\nend\n".encode(), "results.txt": b"3 passed\n", "image.bin": b"\xff\x00\x01"}
LATER = "2030-02-01T00:00:00Z"


def packed(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, (2030, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue()


def receipt(data: bytes, missing: str | None = None, **changes: Any) -> Record:
    world = World(CPU)
    world.artifacts = [{"id": 9, "name": "evidence", "digest": sha256(data), "size_in_bytes": len(data), "expired": False,
                        "expires_at": LATER, **changes}]
    if missing:
        world.missing.add(f"{world.base}/{missing}")
    return world.collect()[-1]


def processed(files: dict[str, bytes] | None = None, **options: Any) -> tuple[Record, dict[str, bytes]]:
    data = packed(FILES if files is None else files)
    stored: dict[str, bytes] = {}
    record = process(receipt(data), 9, data, **{"at": AFTER, "secrets": [SECRET], "write": stored.__setitem__, "enabled": True, **options})
    return record, stored


def build() -> dict[str, bytes]:
    record, _ = processed()
    leaked = copy(record)
    leaked["payload"]["members"][0]["content"] = "synthetic"
    return {"valid/processed.json": encode(record), "invalid/unknown_field--content.json": encode(reseal(leaked))}
