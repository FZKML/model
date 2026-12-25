"""Invented pages of a model hub and a package index."""

import hashlib
import json
from typing import Any

SEEN = "2030-01-01T00:00:00Z"
CONTENT = {
    ".gitattributes": b"x", "1_Pooling/config.json": b'{"pooling": "last"}', "LICENSE": b"Synthetic licence", "README.md": b"# Tiny",
    "config.json": b"{}", "model.safetensors": b"weights", "tokenizer.json": b'{"t": 1}', "tokenizer_config.json": b'{"add_bos": false}',
    "parser.py": b"print()",
}
STORED = ("model.safetensors", "tokenizer.json")


def hub(content: dict[str, bytes] | None = None, **changes: Any) -> bytes:
    files = []
    for path, data in (CONTENT if content is None else content).items():
        item: dict[str, Any] = {
            "rfilename": path, "size": len(data),
            "blobId": hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest(),
        }
        if path in STORED:
            item["lfs"] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "pointerSize": 1}
        files.append(item)
    return json.dumps({
        "id": "synthetic/tiny", "sha": "a" * 40, "gated": False, "siblings": files, "cardData": {"license": "apache-2.0"},
        "safetensors": {"parameters": {"BF16": 12}, "total": 12}, "config": {"architectures": ["Tiny"]}, **changes,
    }).encode()


def index(**changes: Any) -> bytes:
    info = {"name": "tinyserve", "version": "1.2.0", "license_expression": "MIT", "requires_dist": [
        "numpy>=1.0", 'pytest; extra == "test"'], **changes}
    return json.dumps({"info": info, "urls": [
        {"filename": "tinyserve-1.2.0.tar.gz", "size": 5, "yanked": False, "digests": {"sha256": "1" * 64}},
        {"filename": "tinyserve-1.2.0-py3-none-any.whl", "size": 5, "yanked": True, "digests": {"sha256": "2" * 64}},
    ]}).encode()
