"""Find unsafe and assembly sites in Rust source without compiling or running it.

A lexer and a site scanner. Macros are not expanded, so code a macro generates
is not seen; macro definitions are recorded instead.
"""

import posixpath
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple

from fzkml_common import ContractError, sha256


class Token(NamedTuple):
    kind: str  # ident, str, life, lit, punct
    text: str
    start: int
    end: int


# Rust also treats these two direction marks as white space.
_SPACE = re.compile(r"[\s\u200e\u200f]+")
_RAW = re.compile(r'(?:br|cr|r)(#*)"')
_STRING = re.compile(r'[bc]?"(?:[^"\\]|\\.)*"', re.S)
_CHAR = re.compile(r"b?'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^\\'])'", re.S)
_LIFE = re.compile(r"'[^\W\d]\w*")
_IDENT = re.compile(r"(?:r#)?[^\W\d]\w*")
_NUMBER = re.compile(r"\d\w*(?:\.\d\w*)?")
_CLOSE = {"(": ")", "[": "]", "{": "}"}


def lex(text: str) -> tuple[list[Token], list[tuple[int, int]]]:
    """Tokens, and the spans of comments."""
    tokens, comments, i = [], [], 0
    while i < len(text):
        if match := _SPACE.match(text, i):
            i = match.end()
        elif text.startswith("//", i):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            comments.append((i, end))
            i = end
        elif text.startswith("/*", i):
            depth, end = 1, i + 2
            while depth:
                mark = re.compile(r"/\*|\*/").search(text, end)
                if not mark:
                    raise ContractError("unreadable_source")
                depth += 1 if mark[0] == "/*" else -1
                end = mark.end()
            comments.append((i, end))
            i = end
        elif match := _RAW.match(text, i):
            end = text.find('"' + match[1], match.end())
            if end < 0:
                raise ContractError("unreadable_source")
            end += 1 + len(match[1])
            tokens.append(Token("str", text[i:end], i, end))
            i = end
        else:
            for kind, pattern in (("str", _STRING), ("lit", _CHAR), ("life", _LIFE),
                                  ("ident", _IDENT), ("lit", _NUMBER)):
                if match := pattern.match(text, i):
                    tokens.append(Token(kind, match[0].removeprefix("r#"), i, match.end()))
                    break
            else:
                if text[i] == '"':
                    raise ContractError("unreadable_source")
                tokens.append(Token("punct", text[i], i, i + 1))
            i = tokens[-1].end
    return tokens, comments


# What a reviewer has to settle for an operation. A prompt for review, not a finding.
_RULES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple(
    (re.compile(pattern), codes) for pattern, codes in (
        (r"\bfrom_raw_parts|\bfrom_raw\b|\bas_ref\b|\bas_mut\b|\bNonNull\b|& ?(?:mut )?\*"
         r"|\* ?(?:mut|const|self|ptr|p)\b",
         ("aliasing", "alignment", "initialization", "lifetime")),
        (r"\b(?:read|write|copy|copy_nonoverlapping|write_bytes|replace|swap)(?:_unaligned)? \(",
         ("aliasing", "alignment", "initialization")),
        (r"_volatile\b", ("alignment", "ordering")),
        (r"\btransmute|\bassume_init|\bzeroed\b|\bMaybeUninit\b", ("initialization", "alignment")),
        (r"\bAtomic|\bfence\b|\bmfence\b|\bsfence\b|\blfence\b|\binvlpg\b|\bwbinvd\b|\bcr3\b", ("ordering",)),
        (r"\bSend\b|\bSync\b|\bstatic mut\b|\bUnsafeCell\b", ("concurrency", "aliasing")),
        (r"\bcli\b|\bsti\b|\blidt\b|\biretq?\b|\bhlt\b|\bint3\b|\birq|\binterrupt", ("interrupts",)),
        (r"\bdma|\bphys_addr\b|\bbus_addr", ("dma",)),
        (r"\bunwrap\b|\bexpect\b|\bpanic\b|\bassert", ("panic",)),
        (r"\bdealloc\b|\balloc\b|\bdrop_in_place\b|\bBox\b", ("lifetime",)),
    )
)
_BY_KIND = {
    "unsafe_block": (), "unsafe_fn": ("caller",), "unsafe_trait": ("caller",),
    "unsafe_impl": ("caller",), "extern_block": ("abi", "caller"),
    "static_mut": ("aliasing", "concurrency"), "asm": ("abi", "ordering"),
    "global_asm": ("abi",), "naked_asm": ("abi",), "unsafe_attr": ("abi",),
    "macro_def": (), "build_script": (), "include": (), "unsafe_other": ("caller",),
}
_UNSAFE_ATTRS = ("no_mangle", "export_name", "link_section", "naked")
_MACRO_ATTRS = ("proc_macro", "proc_macro_attribute", "proc_macro_derive")
_ITEMS = ("async", "const", "enum", "extern", "fn", "impl", "macro_rules", "mod", "static", "struct",
          "trait", "type", "unsafe", "use")
_MAX_CFG_DEPTH = 64


def obligations(kind: str, text: str) -> list[str]:
    found = set(_BY_KIND[kind])
    for pattern, codes in _RULES:
        if pattern.search(text):
            found.update(codes)
    return sorted(found)


# --- cfg predicates --------------------------------------------------------

def evaluate(predicate: str, active: frozenset[str], known: frozenset[str]) -> str:
    """YES, NO or UNKNOWN. ``known`` names the cfg keys the target description covers."""
    tokens = [token.text for token in lex(predicate)[0]]
    position = depth = 0

    def take(expected: str | None = None) -> str:
        nonlocal position
        if position >= len(tokens) or (expected and tokens[position] != expected):
            raise ContractError("malformed_cfg")
        position += 1
        return tokens[position - 1]

    def one() -> str:
        nonlocal depth
        depth += 1
        if depth > _MAX_CFG_DEPTH:
            raise ContractError("malformed_cfg")
        try:
            return entry_or_group()
        finally:
            depth -= 1

    def entry_or_group() -> str:
        name = take()
        following = tokens[position] if position < len(tokens) else ""
        if name in ("all", "any", "not") and following == "(":
            take("(")
            values = []
            while tokens[position:position + 1] != [")"]:
                values.append(one())
                if tokens[position:position + 1] == [","]:
                    take(",")
            take(")")
            if name == "not":
                if len(values) != 1:
                    raise ContractError("malformed_cfg")
                return {"YES": "NO", "NO": "YES", "UNKNOWN": "UNKNOWN"}[values[0]]
            stop, default = ("NO", "YES") if name == "all" else ("YES", "NO")
            if stop in values:
                return stop
            return "UNKNOWN" if "UNKNOWN" in values else default
        entry = name
        if following == "=":
            take("=")
            value = take()
            if raw := _RAW.match(value):
                value = value[raw.end() - 1:len(value) - len(raw[1])]
            if "\\" in value:
                return "UNKNOWN"  # an escape could spell anything
            entry = f"{name}={value}"
        if entry in active:
            return "YES"
        return "NO" if name in known else "UNKNOWN"

    result = one()
    if position != len(tokens):
        raise ContractError("malformed_cfg")
    return result


# --- sites -----------------------------------------------------------------

class _File:
    def __init__(self, text: str) -> None:
        self.text = text
        self.tokens, self.comments = lex(text)
        self.match: dict[int, int] = {}
        stack = []
        for i, token in enumerate(self.tokens):
            if token.kind != "punct":
                continue
            if token.text in _CLOSE:
                stack.append(i)
            elif token.text in _CLOSE.values():
                if not stack or _CLOSE[self.tokens[stack[-1]].text] != token.text:
                    raise ContractError("unreadable_source")
                self.match[stack.pop()] = i
        if stack:
            raise ContractError("unreadable_source")

    def word(self, i: int) -> str:
        # A string that spells a keyword is not that keyword.
        return self.tokens[i].text if 0 <= i < len(self.tokens) and self.tokens[i].kind != "str" else ""

    def body(self, first: int, last: int) -> str:
        return " ".join(token.text for token in self.tokens[first:last + 1])

    def item_end(self, i: int) -> int:
        """The closing brace or semicolon of the item that starts at ``i``."""
        while i < len(self.tokens):
            if self.word(i) == ";":
                return i
            if self.word(i) in _CLOSE.values():
                return i - 1  # the enclosing group ends first
            if self.word(i) in _CLOSE:
                end = self.match[i]
                if self.word(i) == "{":
                    return end
                i = end
            i += 1
        raise ContractError("unreadable_source")

    def governed_end(self, first: int, start: int) -> int:
        """Where the thing under an attribute ends. When unsure, too early: the rest then stays active.

        ``first`` is the first token of its attributes, ``start`` the first token after them.
        """
        # Only after one of these can a whole item or statement begin. Elsewhere it is a parameter,
        # a field, a variant or a match arm, and the braces that follow may belong to something else.
        opens = first == 0 or self.word(first - 1) in (";", "{", "}")
        i = j = start
        if opens:
            if self.word(j) == "pub":
                j = self.match[j + 1] + 1 if self.word(j + 1) == "(" else j + 1
            if self.word(j) in _ITEMS:
                return self.item_end(start)
        angles = 0
        while i < len(self.tokens):
            word, before = self.word(i), self.word(i - 1)
            if word in (",", ";", "|"):
                return i
            if word in _CLOSE.values():
                return i - 1
            if word == "{":
                arm = before == ">" and self.word(i - 2) == "="
                return self.match[i] if opens or arm else i - 1
            if word == "<":
                angles += 1
            elif word == ">" and before not in ("=", "-"):
                angles -= 1
                if angles < 0:
                    return i - 1
            i = self.match[i] + 1 if word in _CLOSE else i + 1
        raise ContractError("unreadable_source")

    def comment_above(self, position: int) -> str:
        """Comments and doc comments that end just before the statement at ``position``."""
        line = self.text.rfind("\n", 0, position) + 1
        found = []
        for start, end in reversed(self.comments):
            if end > position:
                continue
            between = self.text[end:line] if end <= line else ""
            # Attributes may stand between a comment and its item.
            if re.sub(r"(?m)^\s*#\[.*\]\s*$", "", between).strip():
                break
            found.append(self.text[start:end])
            line = self.text.rfind("\n", 0, start) + 1
        return "\n".join(reversed(found))


def _attributes(file: _File) -> list[tuple[int, int, bool]]:
    """(first token, last token, inner) of every attribute."""
    found = []
    for i in range(len(file.tokens)):
        if file.word(i) == "#":
            j = i + 2 if file.word(i + 1) == "!" else i + 1
            if file.word(j) == "[" and j in file.match:
                found.append((i, file.match[j], j == i + 2))
    return found


_INCLUDES = ("include", "include_str", "include_bytes")
_ASSEMBLY = ("asm", "global_asm", "naked_asm")
# These make the assembler read a file that nobody would see here.
_ASSEMBLER_READS = re.compile(rb"\.(?:incbin|include)\b", re.I)

Read = Callable[[str], bytes | None]
"""Repository path to its bytes, or None if there is no such regular file."""


def _pinned(file: _File, path: str, first: int, last: int, read: Read) -> list[tuple[str, str]]:
    """(path, digest) of each file that a site pastes in. One that cannot be named and read is an error."""
    found = []
    for i in range(first, last + 1):
        if file.word(i) not in _INCLUDES or file.word(i + 1) != "!":
            continue
        inside = file.tokens[i + 3:file.match.get(i + 2, i + 2)]
        if len(inside) == 2 and inside[1].text == ",":
            inside = inside[:1]
        if len(inside) != 1 or not re.fullmatch(r'"[^"\\]+"', inside[0].text):
            raise ContractError("unreadable_source")
        name = posixpath.normpath(posixpath.join(posixpath.dirname(path), inside[0].text[1:-1]))
        data = None if name.startswith(("/", "../")) else read(name)
        if data is None:
            raise ContractError("unreadable_source")
        if _ASSEMBLER_READS.search(data):
            raise ContractError("unreadable_source")
        found.append((name, sha256(data)))
    return found


def scan(path: str, text: str, read: Read | None = None) -> list[dict[str, Any]]:
    """Sites in one file, in source order, without target information.

    With ``read``, the digest of a site covers the files it pastes in, so assembly kept in its own
    file is part of the site. Without it, only the Rust text counts.
    """
    file = _File(text)
    attributes = _attributes(file)
    inside_attribute = {i for first, last, _ in attributes for i in range(first, last + 1)}
    count = len(file.tokens)

    # cfg predicates apply to the item, block or file that follows them.
    regions: list[tuple[int, int, str]] = []
    after = {first: last for first, last, inner in attributes if not inner}
    ends = {last: first for first, last, _ in attributes}
    for first, last, inner in attributes:
        name = file.word(first + (3 if inner else 2))
        if name != "cfg":
            continue
        opening = first + (4 if inner else 3)
        if file.word(opening) != "(":
            raise ContractError("unreadable_source")
        predicate = file.text[file.tokens[opening].end:file.tokens[file.match[opening]].start]
        predicate = " ".join(predicate.split())
        if inner:
            # An inner attribute covers the enclosing braces, or the file.
            around = [(a, b) for a, b in file.match.items() if a < first < b and file.word(a) == "{"]
            regions.append((*max(around, default=(0, count - 1)), predicate))
        else:
            start = last + 1
            while start in after:
                start = after[start] + 1
            begin = first
            while begin - 1 in ends:
                begin = ends[begin - 1]
            regions.append((start, file.governed_end(begin, start), predicate))

    names: list[tuple[int, int, str]] = []
    for i in range(count):
        if file.word(i) in ("fn", "mod", "trait", "struct", "static") and i not in inside_attribute:
            named = i + (2 if file.word(i) == "static" and file.word(i + 1) == "mut" else 1)
            if named < count and file.tokens[named].kind == "ident":
                try:
                    names.append((i, file.item_end(i), file.word(named)))
                except ContractError:
                    continue  # `fn(` in a type at the end of a file
        elif file.word(i) == "impl" and i not in inside_attribute:
            brace = next((j for j in range(i, count) if file.word(j) in ("{", ";")), None)
            if brace is not None and brace in file.match:
                header = file.body(i + 1, brace - 1)
                names.append((i, file.match[brace], f"<impl {header}>"[:200]))

    raw: list[tuple[str, int, int]] = []
    for i in range(count):
        word, following = file.word(i), file.word(i + 1)
        if i in inside_attribute and (word != "unsafe" or following == "("):
            continue  # `unsafe(` in an attribute is handled with the attribute
        if word == "unsafe":
            j = i + 1
            while file.word(j) in ("extern", "async", "const") or (
                j < count and file.tokens[j].kind == "str"
            ):
                j += 1
            if file.word(j) == "{" and "extern" in file.body(i, j):
                raw.append(("extern_block", i, file.match[j]))
            elif file.word(j) == "{":
                raw.append(("unsafe_block", i, file.match[j]))
            elif file.word(j) in ("fn", "impl", "trait") and file.word(j + 1) != "(":
                raw.append((f"unsafe_{file.word(j)}", i, file.item_end(j)))
            elif file.word(j) != "fn":
                # Newer or unusual syntax. `unsafe fn(` is only a type.
                raw.append(("unsafe_other", i, i))
        elif word == "extern" and file.word(i - 1) != "unsafe":
            j = i + 2 if i + 1 < count and file.tokens[i + 1].kind == "str" else i + 1
            if file.word(j) == "{":
                raw.append(("extern_block", i, file.match[j]))
        elif word == "static" and following == "mut":
            raw.append(("static_mut", i, file.item_end(i)))
        elif word in ("asm", "global_asm", "naked_asm") and following == "!" and i + 2 in file.match:
            raw.append((word, i, file.match[i + 2]))
        elif word == "macro_rules" and following == "!":
            raw.append(("macro_def", i, file.item_end(i)))
        elif word == "macro" and file.word(i + 2) in ("(", "{"):
            raw.append(("macro_def", i, file.item_end(i)))
        elif word == "include" and following == "!" and i + 2 in file.match:
            raw.append(("include", i, file.match[i + 2]))
    for first, last, _ in attributes:
        words = [file.word(k) for k in range(first, last)]
        marked = any(pair == ("unsafe", "(") for pair in zip(words, words[1:], strict=False))
        for kind, found in (("unsafe_attr", marked or not set(words).isdisjoint(_UNSAFE_ATTRS)),
                            ("macro_def", words[2:3] and words[2] in _MACRO_ATTRS)):
            if found:
                start = last + 1
                while start in after:
                    start = after[start] + 1
                raw.append((kind, first, file.item_end(start)))
    # Cargo runs build.rs at the package root. One under src/ is an ordinary module.
    if path.rsplit("/", 1)[-1] == "build.rs" and "src" not in path.split("/") and count:
        raw.append(("build_script", 0, count - 1))

    sites = []
    copies: dict[tuple[str, str, str], int] = {}
    for kind, first, last in sorted(raw, key=lambda item: (item[1], item[0])):
        body = file.body(first, last)
        inside = [name for a, b, name in names if a <= first <= b and not (a == first and kind == "static_mut")]
        item = "::".join(inside) or "(file)"
        if kind in _ASSEMBLY and _ASSEMBLER_READS.search(body.encode()):
            raise ContractError("unreadable_source")
        pins = _pinned(file, path, first, last, read) if read else []
        fingerprint = sha256("\n".join((body, *(f"{name} {digest}" for name, digest in pins))).encode())
        key = (item, kind, fingerprint)
        copies[key] = copies.get(key, 0) + 1
        begin = first
        while begin and file.word(begin - 1) not in (";", "{", "}"):
            begin -= 1
        above = "\n".join(file.comment_above(file.tokens[i].start) for i in (begin, first))
        sites.append({
            "id": f"{path}#{sha256(item.encode())[7:19]}#{kind}#{fingerprint[7:23]}#{copies[key]}",
            "path": path,
            "line": file.text.count("\n", 0, file.tokens[first].start) + 1,
            "item": item,
            "kind": kind,
            "digest": fingerprint,
            "cfg": sorted({text for a, b, text in regions if a <= first <= b}),
            "documented": "SAFETY:" in above or "# Safety" in above,
            "obligations": obligations(kind, body),
        })
    return sites


def activate(site: Mapping[str, Any], cfg: Iterable[str]) -> str:
    """Whether a site is compiled for a target. ``cfg`` lines are ``rustc --print cfg`` output."""
    # `rustc --print cfg` describes a debug build. A release build of the same target differs in this one.
    active = frozenset(cfg) - {"debug_assertions"}
    known = frozenset(line.split("=", 1)[0] for line in active) | {"test", "miri"}
    states = {evaluate(predicate, active, known) for predicate in site["cfg"]}
    return "NO" if "NO" in states else "UNKNOWN" if "UNKNOWN" in states else "YES"
