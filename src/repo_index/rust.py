"""Rust items from tokens. A lexer and an item scanner, not a compiler.

Macros are not expanded and types are not inferred. Items that a macro
generates are therefore absent, and method calls are recorded by name only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NamedTuple

from fzkml_common import sha256


def _text(value: str) -> str:
    return sha256(value.encode())


class Token(NamedTuple):
    kind: str  # ident, punct, str, life, lit
    text: str
    start: int
    end: int


class RustError(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    crate: str
    kind: str
    root: str
    blob: str
    features: tuple[str, ...]
    no_std: str


@dataclass(frozen=True)
class Declaration:
    target: Target
    visibility: str
    enclosing_modules: tuple[tuple[str, str], ...]


_IDENT = re.compile(r"(?:r#)?[^\W\d]\w*")
_NUMBER = re.compile(r"\d[\w]*(?:\.\d[\w]*)?")
_RAW = re.compile(r'(?:br|cr|r)(#*)"')
_CHAR = re.compile(r"b?'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^\\'])'", re.S)
_OPEN = {"(": ")", "[": "]", "{": "}"}
_MAX_NESTING = 128
KEYWORDS = frozenset(
    "as async await break const continue crate dyn else enum extern false fn for if impl in let "
    "loop match mod move mut pub ref return self Self static struct super trait true type union "
    "unsafe use where while".split()
)


def lex(text: str) -> list[Token]:
    out: list[Token] = []
    i, size = 0, len(text)
    while i < size:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = size if j < 0 else j
        elif text.startswith("/*", i):
            depth, i = 1, i + 2
            while depth:
                a, b = text.find("/*", i), text.find("*/", i)
                if b < 0:
                    raise RustError("unterminated comment")
                if 0 <= a < b:
                    depth, i = depth + 1, a + 2
                else:
                    depth, i = depth - 1, b + 2
        elif m := _RAW.match(text, i):
            close = text.find('"' + m[1], m.end())
            if close < 0:
                raise RustError("unterminated raw string")
            end = close + 1 + len(m[1])
            out.append(Token("str", text[m.end() : close], i, end))
            i = end
        elif c == '"' or text.startswith(('b"', 'c"'), i):
            begin = j = i + (1 if c == '"' else 2)
            while True:
                if j >= size:
                    raise RustError("unterminated string")
                if text[j] == "\\":
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    j += 1
            out.append(Token("str", text[begin:j], i, j + 1))
            i = j + 1
        elif c in "'b" and (m := _CHAR.match(text, i)):
            out.append(Token("lit", m[0], i, m.end()))
            i = m.end()
        elif c == "'":
            m = _IDENT.match(text, i + 1)
            end = m.end() if m else i + 1
            out.append(Token("life", text[i:end], i, end))
            i = end
        elif m := _IDENT.match(text, i):
            out.append(Token("ident", m[0].removeprefix("r#"), i, m.end()))
            i = m.end()
        elif m := _NUMBER.match(text, i):
            # `0..n` must not swallow the range operator; the pattern cannot.
            out.append(Token("lit", m[0], i, m.end()))
            i = m.end()
        else:
            two = text[i : i + 2]
            step = 2 if two in ("::", "->", "=>") else 1
            out.append(Token("punct", text[i : i + step], i, i + step))
            i += step
    return out


class _Scanner:
    def __init__(self, text: str):
        self.text = text
        self.tokens = lex(text)
        self.items: list[dict] = []
        self.uses: list[dict] = []
        self.mods: list[dict] = []
        self.file_cfg: list[str] = []
        self.exported = False
        self.visibility = "private"
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.close = self._match()

    def _match(self) -> dict[int, int]:
        stack, out = [], {}
        for i, t in enumerate(self.tokens):
            if t.kind == "punct" and t.text in _OPEN:
                stack.append(i)
                if len(stack) > _MAX_NESTING:
                    raise RustError("nesting limit")
            elif t.kind == "punct" and t.text in ")]}":
                if not stack or _OPEN[self.tokens[stack[-1]].text] != t.text:
                    raise RustError("unbalanced delimiters")
                out[stack.pop()] = i
        if stack:
            raise RustError("unbalanced delimiters")
        return out

    def line(self, offset: int) -> int:
        from bisect import bisect_right

        return bisect_right(self.starts, offset)

    def at(self, i: int, *texts: str) -> bool:
        return (
            i < len(self.tokens) and self.tokens[i].kind != "str" and self.tokens[i].text in texts
        )

    def joined(self, a: int, b: int) -> str:
        out, previous = "", None
        for t in self.tokens[a:b]:
            word = t.kind in ("ident", "lit", "life")
            if previous and word:
                out += " "
            out += f'"{t.text}"' if t.kind == "str" else t.text
            previous = word
        return out

    def no_std(self) -> str:
        conditional = False
        at = 0
        while self.at(at, "#") and self.at(at + 1, "!") and self.at(at + 2, "["):
            end = self.close[at + 2]
            if end == at + 4 and self.at(at + 3, "no_std"):
                return "declared"
            conditional |= self.conditional_no_std(at + 3, end)
            at = end + 1
        return "conditional" if conditional else "not_declared"

    def conditional_no_std(self, start: int, end: int) -> bool:
        if not (self.at(start, "cfg_attr") and self.at(start + 1, "(") and self.close[start + 1] == end - 1):
            return False
        last = end - 1
        first = self.until(start + 2, last, ",") + 1  # skip the condition
        while first < last:
            next_attr = self.until(first, last, ",")
            if (next_attr == first + 1 and self.at(first, "no_std")) or self.conditional_no_std(first, next_attr):
                return True
            first = next_attr + 1
        return False

    def until(self, i: int, end: int, *stops: str) -> int:
        """Index of the first stop token outside nested delimiters, or `end`."""
        while i < end:
            if self.at(i, *stops):
                return i
            i = self.close.get(i, i) + 1
        return end

    def scan(self, i: int, end: int, scope: tuple[str, ...], cfg: list[str], owner=None):
        while i < end:
            begin, attrs = i, []
            while self.at(i, "#"):
                inner = self.at(i + 1, "!")
                bracket = i + 1 + inner
                if not self.at(bracket, "["):
                    break
                close = self.close[bracket]
                if not inner:
                    attrs.append((bracket + 1, close))
                elif self.at(bracket + 1, "cfg"):
                    self.file_cfg.append(self.joined(bracket + 3, close - 1))
                i = close + 1
                if inner:
                    begin = i
            i = self.item(i, end, begin, attrs, scope, cfg, owner)

    def item(self, i, end, begin, attrs, scope, cfg, owner) -> int:
        if i >= end:
            return end
        cfg = cfg + [self.joined(a + 2, b - 1) for a, b in attrs if self.at(a, "cfg")]
        names = [self.joined(a, b) for a, b in attrs if not self.at(a, "doc")]
        public = self.at(i, "pub")
        self.exported = public and not self.at(i + 1, "(")  # not `pub(crate)`
        self.visibility = "pub" if public else "private"
        if public:
            i += 1
            if self.at(i, "("):
                self.visibility += self.joined(i, self.close[i] + 1)
                i = self.close[i] + 1
        j = i
        while self.at(j, "const", "async", "unsafe", "extern", "default", "safe"):
            j += 1
            if j < end and self.tokens[j].kind == "str":
                j += 1
        if self.at(j, "fn"):
            stop = self.until(j, end, "{", ";")
            if j + 1 >= stop or self.tokens[j + 1].kind != "ident" or stop == end:
                raise RustError("incomplete function")
            stop = self.close.get(stop, stop)
            self.add("fn", self.tokens[j + 1].text, begin, stop, scope, cfg, names, public, owner)
            return stop + 1
        if self.at(j, "{") and any(self.at(k, "extern") for k in range(i, j)):  # foreign items
            self.scan(j + 1, self.close[j], scope, cfg, owner)
            return self.close[j] + 1
        if self.at(j, "trait"):
            stop = self.until(j, end, "{", ";")
            if j + 1 >= stop or self.tokens[j + 1].kind != "ident" or stop == end:
                raise RustError("incomplete trait")
            name, last = self.tokens[j + 1].text, self.close.get(stop, stop)
            self.add("trait", name, begin, last, scope, cfg, names, public, owner, stop)
            if last > stop:
                self.scan(stop + 1, last, (*scope, name), cfg, {"trait": name})
            return last + 1
        if self.at(j, "impl"):
            return self.implementation(j, end, begin, scope, cfg, names)
        i = j if self.at(j, "mod") else i
        word = self.tokens[i].text if self.tokens[i].kind == "ident" else ""
        follows = i + 1 < end and self.tokens[i + 1].kind == "ident"
        if word == "mod" and follows:
            name = self.tokens[i + 1].text
            if self.at(i + 2, "{"):
                last = self.close[i + 2]
                self.add("mod", name, begin, last, scope, cfg, names, public, owner, i + 2)
                self.scan(i + 3, last, (*scope, name), cfg)
                return last + 1
            path = next((n[6:-1] for n in names if n.startswith('path="')), None)
            self.mods.append(
                {"scope": list(scope), "name": name, "cfg": cfg, "path": path, "public": public,
                 "visibility": self.visibility}
            )
            return i + 3
        if word in ("struct", "enum", "union") and follows:
            stop = self.until(i, end, "{", ";")
            stop = self.close.get(stop, stop)
            name = self.tokens[i + 1].text
            self.add(word, name, begin, stop, scope, cfg, names, public, owner)
            return stop + 1
        if word in ("type", "const", "static") and i + 1 < end:
            k = i + 1 + self.at(i + 1, "mut")
            stop = min(self.until(i, end, ";"), end - 1)
            if self.tokens[k].kind == "ident":
                name = self.tokens[k].text
                self.add(word, name, begin, stop, scope, cfg, names, public, owner)
            return stop + 1
        if word == "use":
            stop = self.until(i, end, ";")
            for path, alias in self.use_tree(i + 1, stop, ()):
                self.uses.append(
                    {
                        "scope": list(scope),
                        "path": list(path),
                        "alias": alias,
                        "public": public,
                        "cfg": cfg,
                    }
                )
            return stop + 1
        if word == "macro_rules" and self.at(i + 1, "!") and i + 3 < end:
            stop = self.close.get(i + 3, i + 3)
            name = self.tokens[i + 2].text
            self.add("macro", name, begin, stop, scope, cfg, names, public, owner)
            return stop + 1
        if word:  # macro invocation or a construct this scanner does not model
            stop = self.until(i, end, ";", "{")
            return self.close.get(stop, stop) + 1
        return self.close.get(i, i) + 1

    def implementation(self, j, end, begin, scope, cfg, names) -> int:
        stop = self.until(j, end, "{", ";")
        last = self.close.get(stop, stop)
        k = j + 1
        if self.at(k, "<"):
            k = self.angles(k)
        split, depth, m = None, 0, k
        while m < stop:
            if self.at(m, "<"):
                depth += 1
            elif self.at(m, ">"):
                depth -= 1
            elif depth == 0 and self.at(m, "for") and not self.at(m + 1, "<"):
                split = m
            elif depth == 0 and self.at(m, "where"):
                break
            m = self.close.get(m, m) + 1
        target = self.type_name(split + 1 if split else k, m)
        trait = self.type_name(k, split) if split else None
        header = self.joined(j, m)
        self.add(
            "impl",
            header,
            begin,
            last,
            scope,
            cfg,
            names,
            False,
            {"type": target, "impl_trait": trait},
            stop,
        )
        owner = {"type": target, "impl_trait": trait}
        name = f"<{target} as {trait}>" if trait else target
        self.scan(stop + 1, last, (*scope, name), cfg, owner)
        return last + 1

    def angles(self, k: int) -> int:
        depth = 0
        while k < len(self.tokens):
            depth += self.at(k, "<") - self.at(k, ">")
            k += 1
            if depth == 0:
                break
        return k

    def type_name(self, a: int, b: int) -> str:
        """The path of a type without its generic arguments."""
        parts, depth = [], 0
        for i in range(a, b):
            depth += self.at(i, "<") - self.at(i, ">")
            t = self.tokens[i]
            if depth == 0 and t.kind == "ident" and t.text not in ("dyn", "mut", "const", "unsafe"):
                parts.append(t.text)
        return "::".join(parts) or self.joined(a, b)

    def use_tree(self, i, stop, prefix):
        path = list(prefix)
        while i < stop:
            t = self.tokens[i]
            if t.text == "{":
                k, last = i + 1, self.close[i]
                while k < last:
                    comma = self.until(k, last, ",")
                    if comma > k:
                        yield from self.use_tree(k, comma, tuple(path))
                    k = comma + 1
                return
            if t.text == "as":
                yield tuple(path), self.tokens[i + 1].text
                return
            if t.text != "::":
                path.append(t.text)
            i += 1
        if path and path[-1] == "self":
            path.pop()
        if path:
            yield tuple(path), path[-1]

    def refs(self, a: int, b: int, name_at: int | None):
        paths, methods, strings = set(), set(), set()
        i = a
        while i < b:
            t = self.tokens[i]
            if t.kind == "str" and 2 < len(t.text) < 200 and re.search(r"[/.]", t.text):
                if not re.search(r"\s", t.text):
                    strings.add(t.text)
            if t.kind != "ident" or i == name_at:
                i += 1
                continue
            if i and self.at(i - 1, ".") and not self.at(i - 2, "."):
                if self.at(i + 1, "(", "::"):
                    methods.add(t.text)
                i += 1
                continue
            parts = [t.text]
            while self.at(i + 1, "::") and i + 2 < b and self.tokens[i + 2].kind == "ident":
                parts.append(self.tokens[i + 2].text)
                i += 2
            if len(parts) > 1 or parts[0] not in KEYWORDS:
                paths.add("::".join(parts))
            i += 1
        return sorted(paths), sorted(methods), sorted(strings)

    def add(self, kind, name, a, b, scope, cfg, attrs, public, owner, header_end=None):
        """`header_end` limits a container's digest and references to its header."""
        b = min(b, len(self.tokens) - 1)
        start, stop = self.tokens[a].start, self.tokens[b].end
        limit = b + 1 if header_end is None else header_end
        name_at = next(
            (
                i
                for i in range(a, limit)
                if self.tokens[i].kind == "ident"
                and self.tokens[i].text == name
                and not self.in_attr(a, i)
            ),
            None,
        )
        paths, methods, strings = self.refs(a, limit, name_at)
        shape = "\x1f".join(
            "\x00" if t.kind == "ident" and t.text == name else f"{t.kind[0]}{t.text}"
            for t in self.tokens[a:limit]
        )
        self.items.append(
            {
                "kind": kind,
                "name": name,
                "scope": list(scope),
                "cfg": cfg,
                "attrs": attrs,
                "public": public,
                "owner": owner,
                "span": [self.line(start), self.line(stop - 1)],
                "digest": _text(self.text[start : self.tokens[limit - 1].end]),
                "shape": _text(kind + shape),
                "paths": paths,
                "methods": methods,
                "strings": strings,
                "asserts": self.asserted(a, limit) if kind == "fn" else [],
                "signature": self.signature(kind, a, limit),
                "exported": self.exported,
                "visibility": self.visibility,
                "exports": self.pyo3_members(a, limit)
                if any(n.split("(")[0].strip() == "pymodule" for n in attrs)
                else [],
            }
        )

    def signature(self, kind: str, a: int, limit: int) -> str:
        """What a user of the item sees: everything but a function's body."""
        stop = self.until(a, limit, "{", ";") if kind == "fn" else limit
        return _text(kind + "\x1f".join(f"{t.kind[0]}{t.text}" for t in self.tokens[a:stop]))

    def asserted(self, a: int, b: int) -> list[str]:
        """Names in assertion macros, directly or through a `let` binding."""
        checked, given = [], {}
        for i in range(a, b):
            t = self.tokens[i]
            if t.kind != "ident":
                continue
            if t.text.removeprefix("debug_") in ("assert", "assert_eq", "assert_ne", "prop_assert",
                                                 "prop_assert_eq") and self.at(i + 1, "!"):
                checked.append((i + 3, self.close.get(i + 2, i + 2)))
            elif t.text == "let":
                stop = self.until(i, b, ";")
                equals = self.until(i, stop, "=")
                for word in self.tokens[i + 1 : equals]:
                    if word.kind == "ident" and word.text not in KEYWORDS:
                        given.setdefault(word.text, []).append((equals + 1, stop))
        found: set[str] = set()
        while checked:
            for path in self.refs(*checked.pop(), None)[0]:
                found.add(path)
                checked += given.pop(path, [])
        return sorted(found)

    def in_attr(self, a: int, i: int) -> bool:
        while self.at(a, "#"):
            close = self.close[a + 1]
            if i <= close:
                return True
            a = close + 1
        return False

    def pyo3_members(self, a: int, b: int) -> list[list[str]]:
        out = []
        for i in range(a, b):
            if self.at(i, "wrap_pyfunction") and self.at(i + 2, "("):
                stop = self.until(i + 3, self.close[i + 2], ",")
                out.append(["fn", self.joined(i + 3, stop).replace(" ", "")])
            elif self.at(i, "add_class") and self.at(i + 1, "::") and self.at(i + 2, "<"):
                out.append(["class", self.type_name(i + 3, self.angles(i + 2) - 1)])
            elif self.at(i, "add") and self.at(i + 1, "(") and self.tokens[i + 2].kind == "str":
                inner = self.refs(i + 3, self.close[i + 1], None)[0]
                out.append(["value", self.tokens[i + 2].text, *inner[:1]])
        return sorted(out)


def extract(text: str) -> dict:
    scanner = _Scanner(text)
    scanner.scan(0, len(scanner.tokens), (), [])
    for row in (*scanner.items, *scanner.mods, *scanner.uses):
        row["cfg"] = scanner.file_cfg + row["cfg"]
    return {"items": scanner.items, "uses": scanner.uses, "mods": scanner.mods,
            "no_std": scanner.no_std()}
