"""Compare a stored research package with its checksum list and with its staged copy."""

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, sha256

from .batches import Batch, screen

_LINE = re.compile(r"([0-9A-Fa-f]{64}) [ *](.+)")


def read_sidecar(text: str) -> dict[str, str]:
    """Read ``<sha256>  <name>`` lines. One bad line refuses the whole list."""
    listed: dict[str, str] = {}
    for line in text.removeprefix("\ufeff").splitlines():
        if not line.strip():
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            raise ContractError("invalid_checksum_line")
        name = match[2]
        if name != name.strip() or name in listed:
            raise ContractError("ambiguous_name")
        listed[name] = "sha256:" + match[1].lower()
    return listed


def compare_files(
    listed: Mapping[str, str], present: Iterable[str], read: Callable[[str], bytes],
    expected: int | None = None,
) -> dict[str, Any]:
    """Compare every listed checksum with the stored file.

    ``read`` returns the bytes, or raises ContractError if it cannot. A file with an evaluator-only name
    is never read, so its checksum stays unconfirmed.
    """
    stored = set(present)
    files = []
    for name in sorted(listed.keys() | stored):
        if name not in stored:
            status = "missing"
        elif screen(name) == "restricted":
            status = "restricted"
        elif name not in listed:
            status = "unlisted"
        else:
            try:
                status = "matched" if sha256(read(name)) == listed[name] else "changed"
            except ContractError:
                status = "unreadable"
        files.append({"name": name, "status": status})
    counts = Counter(file["status"] for file in files)
    if counts["changed"]:
        status = "contradicted"
    elif not listed or counts["matched"] != len(files) or expected not in (None, len(listed)):
        status = "incomplete"
    else:
        status = "verified"
    return {"status": status, "listed": len(listed), "expected": expected, "files": files}


def compare_tables(original: Batch, staged: Batch, expected: int | None = None) -> dict[str, Any]:
    """Pair the tables of two batches and compare them row by row. Keys only, never content."""
    tables = []
    if original.namespace != staged.namespace:
        raise ContractError("namespace_mismatch")
    for name in sorted(original.tables.keys() | staged.tables.keys()):
        left, right = _digests(original, name), _digests(staged, name)
        row: dict[str, Any] = {
            "table": name,
            "rows": [len(original.tables.get(name, ())), len(staged.tables.get(name, ()))],
            "changed": [], "only_original": [], "only_staged": [], "repeated": [],
        }
        for key in sorted(left.keys() | right.keys()):
            if key not in right:
                row["only_original"].append(key)
            elif key not in left:
                row["only_staged"].append(key)
            elif left[key] != right[key]:
                row["changed"].append(key)
            if max(sum(left[key].values()), sum(right[key].values())) > 1:
                row["repeated"].append(key)
        if name not in staged.tables or name not in original.tables:
            row["status"] = "unpaired"
        elif left == right:
            row["status"] = "matched"
        else:
            row["status"] = "different"
        tables.append(row)
    same = all(table["status"] == "matched" for table in tables)
    if original.excluded != staged.excluded or not tables or expected not in (None, len(tables)):
        status = "incomplete"
    else:
        status = "verified" if same else "contradicted"
    return {
        "status": status, "tables": tables, "expected": expected,
        "matched_rows": sum(table["rows"][0] for table in tables if table["status"] == "matched"),
    }


def _digests(batch: Batch, name: str) -> dict[str, Counter[str]]:
    found: dict[str, Counter[str]] = defaultdict(Counter)
    for row in batch.tables.get(name, ()):
        found[row.key][row.digest] += 1
    return found
