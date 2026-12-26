"""Documentation that may no longer describe the code."""

from __future__ import annotations

import re
from typing import Any

from . import facts
from .index import Index, compare
from .source import Source

_NAMED = ("names", "mentions")
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_PATH = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_./-]*\.[A-Za-z0-9]{1,5}\Z")


def drift(old: Index, new: Index) -> list[dict[str, Any]]:
    """Sections whose own text is unchanged although something they name changed or went away.

    ``gone`` is an error in the text. ``interface`` and ``body`` only ask for a second look.
    """
    changes = compare(old, new)
    renamed = {row["from"]: row["to"] for row in changes["rename_candidates"] if row["unique"]}
    interface, changed = set(changes["interface_changed"]), set(changes["changed"])
    rows = []
    for key, section in sorted(old.symbols.items()):
        after = new.symbols.get(key)
        if section["kind"] != "section" or after is None or after["digest"] != section["digest"]:
            continue
        for edge in old.outgoing(key):
            target = edge["target"]
            if edge["kind"] not in _NAMED:
                continue
            if target not in new.symbols:
                status = "gone"
            elif old.symbols[target]["kind"] == "file" or target not in changed:
                continue  # A file differs after any edit. That says nothing about the text.
            else:
                status = "interface" if target in interface else "body"
            rows.append({
                "section": key, "path": after["path"], "line": after["span"][0], "names": target,
                "status": status, "renamed_to": renamed.get(target),
            })
    return rows


def dangling(source: Source) -> list[dict[str, Any]]:
    """Paths in code spans of tracked Markdown that name a tracked folder but no tracked file.

    One commit is enough for this. ``elsewhere`` lists tracked files that end with the same path:
    then the text is only short, such as a path inside a crate. Only paths below a tracked
    top-level folder are judged, which leaves out most build output and other repositories.
    """
    files = {entry.path for entry in source.entries}
    folders = {path.rsplit("/", n)[0] for path in files for n in range(1, path.count("/") + 1)}
    tops = {path.split("/")[0] for path in files if "/" in path}
    rows = []
    for entry in source.entries:
        if entry.kind != "blob" or facts.classify(entry.path) != "markdown":
            continue
        try:
            text = source.blob(entry.oid).decode()
        except UnicodeDecodeError:
            continue
        base = entry.path.rpartition("/")[0]
        for number, line in enumerate(text.split("\n"), 1):
            for span in _CODE_SPAN.findall(line):
                path = span.split(":")[0].removeprefix("./")
                if not _PATH.match(path) or path.split("/")[0] not in tops:
                    continue
                if path not in files | folders and f"{base}/{path}" not in files:
                    rows.append({
                        "path": entry.path, "line": number, "names": path,
                        "elsewhere": sorted(name for name in files if name.endswith(f"/{path}")),
                    })
    return rows
