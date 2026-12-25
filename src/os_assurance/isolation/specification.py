"""What each control has to show, tied to the text of the OS decision records it comes from.

``cases.json`` lists, for one OS commit, the digest of every section that was read and the cases a
control needs. When a section changes, nobody has read the new text yet, so its controls are unknown.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, payload_digest, seal, sha256

__all__ = ["CASES", "cases_of", "digest_of", "section", "specification"]

_HERE = Path(__file__).parent
_CASES = json.loads((_HERE / "cases.json").read_text(encoding="utf-8"))
_CONTROLS = json.loads((_HERE / "controls.json").read_text(encoding="utf-8"))
if _CASES["revision"] != _CONTROLS["revision"]:
    raise RuntimeError("cases.json and controls.json name different OS commits")
CASES: dict[str, dict[str, Any]] = {item["control"]: item for item in _CASES["controls"]}
_PINNED = {(item["path"], item["heading"]): item["digest"] for item in _CASES["sections"]}
_RULES = {item["control"]: item for item in _CONTROLS["controls"]}


def cases_of(control: str) -> frozenset[str]:
    return frozenset(item["case"] for item in CASES[control]["cases"])


def digest_of(control: str) -> str:
    """The rule, its cases and the exact text they were read from."""
    entry = CASES[control]
    return payload_digest({
        "rule": _RULES[control], "cases": entry["cases"],
        "sections": [[path, heading, _PINNED[path, heading]] for path, heading in entry["sections"]],
    })


def section(document: bytes, heading: str) -> bytes | None:
    """One section with its subsections, or None if it is not there exactly once."""
    found: list[list[bytes]] = []
    level, fenced = 0, False
    for line in document.splitlines(keepends=True):
        if line.lstrip().startswith(b"```"):
            fenced = not fenced
        depth = len(line) - len(line.lstrip(b"#"))
        if depth and not fenced and line[depth:depth + 1] == b" ":
            if line[depth:].strip() == heading.encode():
                found.append([])
                level = depth
            elif level and depth <= level:
                level = 0
        if level:
            found[-1].append(line)
    return b"".join(found[0]) if len(found) == 1 else None


def specification(commit: str, read: Callable[[str], bytes | None], *, created_at: str) -> Record:
    """Compare the decision records of ``commit`` with the text the controls were read from.

    ``read`` returns a file of exactly that commit, or None.
    """
    states: dict[tuple[str, str], str] = {}
    files: dict[str, bytes | None] = {}
    for (path, heading), pinned in _PINNED.items():
        if path not in files:
            files[path] = read(path)
        document = files[path]
        text = section(document, heading) if document is not None else None
        states[path, heading] = "MISSING" if text is None else \
            "CURRENT" if sha256(text) == pinned else "CHANGED"
    rows = []
    for name, entry in CASES.items():
        seen = {states[path, heading] for path, heading in entry["sections"]}
        if not seen:
            raise ContractError("control_without_source")
        rows.append({
            "control": name, "specification": digest_of(name), "implementation": entry["implementation"],
            "state": "MISSING" if "MISSING" in seen else "CHANGED" if "CHANGED" in seen else "CURRENT",
            "changed": sorted(f"{path}#{heading}" for path, heading in map(tuple, entry["sections"])
                              if states[path, heading] != "CURRENT"),
        })
    current = all(row["state"] == "CURRENT" for row in rows)
    return seal(
        kind="isolation.specification", subject_id=f"isolation:specification:{commit}",
        payload={"schema_version": "1.0.0", "read_at": _CASES["revision"], "source_commit": commit,
                 "controls": rows},
        purpose="evidence", actor={"id": "tool:isolation-map", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION",
        reasons=["specification_current" if current else "specification_changed"],
        invalidated_by=["control_list_changed", "source_commit_changed"],
    )
