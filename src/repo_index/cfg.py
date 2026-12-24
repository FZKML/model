"""Three-valued evaluation of Rust cfg predicates against a declared selection."""

from __future__ import annotations

from .rust import Token, lex


def evaluate(predicate: str, features: frozenset[str], flags: dict[str, bool | str]) -> bool | None:
    """True, False, or None when the selection does not decide the predicate."""
    tokens = lex(predicate)
    value, end = _parse(tokens, 0, features, flags)
    return value if end == len(tokens) else None


def _parse(tokens: list[Token], i: int, features, flags) -> tuple[bool | None, int]:
    if i >= len(tokens) or tokens[i].kind != "ident":
        return None, len(tokens)
    name = tokens[i].text
    following = tokens[i + 1].text if i + 1 < len(tokens) else ""
    if following == "(":
        values, i = [], i + 2
        while i < len(tokens) and tokens[i].text != ")":
            value, i = _parse(tokens, i, features, flags)
            values.append(value)
            if i < len(tokens) and tokens[i].text == ",":
                i += 1
        if name == "not":
            result = None if values[:1] in ([None], []) else not values[0]
        elif name == "all":
            result = False if False in values else None if None in values else True
        elif name == "any":
            result = True if True in values else None if None in values else False
        else:
            result = None
        return result, i + 1
    if following == "=" and i + 2 < len(tokens):
        text = tokens[i + 2].text
        if name == "feature":
            return text in features, i + 3
        return (None if name not in flags else flags[name] == text), i + 3
    known = flags.get(name)
    return (known if isinstance(known, bool) else None), i + 1


def combine(predicates: list[str], features: frozenset[str], flags: dict) -> str:
    values = [evaluate(p, features, flags) for p in predicates]
    return "inactive" if False in values else "unknown" if None in values else "active"
