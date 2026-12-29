"""Make a citation, and check one against the pinned bytes. Nothing is shown before that."""

from __future__ import annotations

import re
from typing import Any

from fzkml_common import ContractError, sha256

from .workspace import View

Citation = dict[str, Any]
_NAMED = {
    "fn", "function", "method", "struct", "enum", "trait", "class", "const", "static", "type",
    "macro", "mod",
}


def cite(view: View, path: str, span: tuple[int, int], symbol: str) -> Citation:
    """Cite lines that exist. The symbol's name must stand in them if its kind has a name."""
    found = {
        "repository": view.source.repo_id,
        "commit": view.source.commit,
        "tree": view.source.tree,
        "path": path,
        "blob": view.blobs.get(path, ""),
        "span": list(span),
        "lines": sha256(_quoted(view, path, span).encode()),
        "symbol": symbol,
    }
    resolve(view, found)
    return found


def cite_symbol(view: View, key: str) -> Citation:
    symbol = view.index.symbols[key]
    if symbol["blob"] != view.blobs.get(symbol["path"]):
        raise ContractError("citation_mismatch")
    (first, last), size = symbol["span"], len(view.lines(symbol["path"]))
    if not size:
        raise ContractError("empty_file")
    # The index counts the end of the last line as a line of its own in some documents.
    return cite(view, symbol["path"], (first, min(last, size)), key)


def resolve(view: View, citation: Citation) -> str:
    """The cited text, or ``citation_mismatch``. Used on every citation before it is shown."""
    source = view.source
    if (citation["repository"], citation["commit"], citation["tree"]) != (
        source.repo_id, source.commit, source.tree,
    ) or view.blobs.get(citation["path"]) != citation["blob"]:
        raise ContractError("citation_mismatch")
    text = _quoted(view, citation["path"], tuple(citation["span"]))
    if sha256(text.encode()) != citation["lines"]:
        raise ContractError("citation_mismatch")
    symbol = view.index.symbols.get(citation["symbol"])
    if symbol is not None and symbol["kind"] in _NAMED:
        name = re.split(r"::|\.", symbol["name"])[-1]
        if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text):
            raise ContractError("citation_mismatch")
    return text


def declared_value(view: View, citation: Citation) -> dict[str, Any]:
    """Return a parsed numeric declaration from a readable, pinned rule citation."""
    resolve(view, citation)
    node = view.spec.nodes.get(citation["symbol"]) if view.spec else None
    if node is None or node["standing"] != "normative" or not node["cite"]:
        raise ContractError("rule_not_established")
    place, value = node["cite"], node["value"]
    if (place["path"], [place["start"], place["end"]]) != (citation["path"], citation["span"]):
        raise ContractError("citation_mismatch")
    if value["type"] not in ("interval", "parameter"):
        raise ContractError("rule_not_established")
    return dict(value)


def _quoted(view: View, path: str, span: tuple[int, ...]) -> str:
    lines, (first, last) = view.lines(path), span
    if not 1 <= first <= last <= len(lines):
        raise ContractError("citation_mismatch")
    return "\n".join(lines[first - 1 : last])
