"""Specifications, decision records, JSON contracts and workflows."""

from __future__ import annotations

import json
import re

from fzkml_common import sha256

from .text import split_lines

_PATHLIKE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.\-/]*[A-Za-z0-9_]")
_CODE = re.compile(r"`([A-Za-z_][\w]*(?:(?:::|\.)[A-Za-z_]\w*)*)(?:\(\))?`")
_SURROGATE = re.compile("[\ud800-\udfff]")
_ADR = re.compile(r"(?:^|/)(?:ADR-)?(\d{3,4})-[^/]*\.md$", re.I)


def _text(value: str) -> str:
    return sha256(value.encode())


class DocumentError(ValueError):
    pass


def mentions(text: str) -> list[str]:
    """Tokens that may be repository paths. The linker keeps only tracked ones."""
    return sorted({m[0] for m in _PATHLIKE.finditer(text) if "/" in m[0] or "." in m[0]})


def markdown(path: str, text: str) -> dict:
    lines, headings, fence = split_lines(text), [], None
    for number, line in enumerate(lines, 1):
        mark = re.match(r"\s*(```+|~~~+)", line)
        if mark:
            fence = None if fence and mark[1].startswith(fence) else fence or mark[1]
        elif not fence and (m := re.match(r"(#{1,6})\s+(.+?)\s*#*$", line)):
            headings.append((number, len(m[1]), m[2]))
    sections = []
    for i, (number, level, title) in enumerate(headings):
        end = headings[i + 1][0] - 1 if i + 1 < len(headings) else len(lines)
        body = "\n".join(lines[number - 1 : end])
        sections.append(
            {
                "title": title,
                "level": level,
                "span": [number, end],
                "digest": _text(body),
                "mentions": mentions(body),
                "code": sorted(set(_CODE.findall(body))),
            }
        )
    adr = _ADR.search(path)
    status = re.search(r"^(?:[-*]\s*)?\**status\**\s*:\s*\**\s*([\w -]+)", text, re.I | re.M)
    return {
        "title": headings[0][2] if headings else None,
        "sections": sections,
        "adr": adr[1] if adr else None,
        "status": status[1].strip() if status else None,
        "lines": max(1, len(lines)),
        "mentions": mentions(text),
    }


def _no_duplicates(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise DocumentError("duplicate key")
    return out


def _name(value) -> str | None:
    if value is not None and (not isinstance(value, str) or _SURROGATE.search(value)):
        raise DocumentError("wrong type")
    return value


def _names(value) -> list[str]:
    if not isinstance(value, dict):
        raise DocumentError("wrong type")
    return sorted(_name(name) for name in value)


def _definition(name: str, body: object) -> dict:
    """One entry of ``$defs``. Its digest ignores layout and key order, not values."""
    refs, stack = set(), [body]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            if isinstance(value.get("$ref"), str):
                refs.add(value["$ref"])
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    try:
        content = json.dumps(body, sort_keys=True).encode()
    except (ValueError, RecursionError) as error:
        raise DocumentError(type(error).__name__) from None
    return {"name": name, "digest": sha256(content), "refs": sorted(refs)}


def json_document(text: str) -> dict:
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates)
    except DocumentError:
        raise
    except (ValueError, RecursionError) as error:
        raise DocumentError(type(error).__name__) from None
    strings, refs, stack = set(), set(), [data]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            if isinstance(value.get("$ref"), str):
                refs.add(value["$ref"])
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
        elif (
            isinstance(value, str)
            and value.isprintable()
            and re.fullmatch(r"(?=.*[/.]).{1,199}", value)
        ):
            strings.add(value)
    top = data if isinstance(data, dict) else {}
    if any(_SURROGATE.search(name) for name in (*refs, *top)):
        raise DocumentError("unpaired surrogate")
    schema = "$schema" in top and ("properties" in top or "$defs" in top or "$id" in top)
    return {
        "schema": schema,
        "id": _name(top.get("$id")) if schema else None,
        "defs": [_definition(name, top["$defs"][name]) for name in _names(top.get("$defs", {}))]
        if schema
        else [],
        "refs": sorted(refs),
        "keys": sorted(top),
        "lines": max(1, len(split_lines(text))),
        "mentions": sorted({m for s in strings for m in mentions(s)}),
    }


def workflow(text: str) -> dict:
    """Jobs, needs, uses and run steps from block-style YAML.

    This is a line scanner, not a YAML parser: anchors and flow-style job maps
    are not modelled. Path mentions still cover the whole file.
    """
    lines, jobs, name, inside, indent = split_lines(text), [], None, False, None
    for number, line in enumerate(lines, 1):
        bare = line.split(" #")[0].rstrip()
        if not bare.strip() or bare.lstrip().startswith("#"):
            continue
        depth = len(bare) - len(bare.lstrip())
        if depth == 0:
            inside = bare == "jobs:"
            if m := re.match(r"name:\s*(.+)", bare):
                name = m[1].strip("'\"")
            continue
        if not inside:
            continue
        indent = depth if indent is None else indent
        if depth == indent and (m := re.match(r"\s*([\w-]+):\s*$", bare)):
            if jobs:
                jobs[-1]["span"][1] = number - 1
            jobs.append({"name": m[1], "span": [number, len(lines)], "needs": [], "uses": []})
        elif jobs:
            word = bare.strip().removeprefix("- ")
            if m := re.match(r"uses:\s*(\S+)", word):
                jobs[-1]["uses"].append(m[1].strip("'\""))
            elif depth > indent and (m := re.match(r"needs:\s*(.+)", word)):
                jobs[-1]["needs"] += re.findall(r"[\w-]+", m[1])
    for job in jobs:
        body = "\n".join(lines[job["span"][0] - 1 : job["span"][1]])
        job["digest"], job["mentions"] = _text(body), mentions(body)
        job["uses"], job["needs"] = sorted(set(job["uses"])), sorted(set(job["needs"]))
    return {"name": name, "jobs": jobs, "lines": max(1, len(lines)), "mentions": mentions(text)}
