"""Python items from the standard syntax tree. Source is parsed, never run."""

from __future__ import annotations

import ast
import re

from fzkml_common import sha256

from .text import split_lines


def _text(value: str) -> str:
    return sha256(value.encode())


class PythonError(ValueError):
    pass


_LAYOUT = {"ctx", "type_comment", "kind", "type_ignores"}


def _stable(node, name: str | None = None):
    """Structure without positions or empty fields.

    ast.dump changes between Python releases, so it cannot feed a digest.
    `name` is blanked to compare renamed definitions.
    """
    if isinstance(node, ast.AST):
        rows = [
            [key, _stable(value, name)]
            for key, value in ast.iter_fields(node)
            if key not in _LAYOUT and value is not None and value != []
        ]
        return [type(node).__name__, *rows]
    if isinstance(node, list):
        return [_stable(item, name) for item in node]
    if isinstance(node, int) and node.bit_length() > 4096:
        return hex(node)  # Python refuses to write very long decimals.
    return "\0" if name is not None and node == name else repr(node)


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return None


def _refs(nodes: list[ast.AST]) -> tuple[list[str], list[str], list[str]]:
    paths, methods, strings = set(), set(), set()
    stack = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Attribute, ast.Name)):
            name = _dotted(node)
            if name:
                paths.add(name)
                continue
            methods.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value.isprintable() and re.fullmatch(r"(?=.*[/.])\S{3,199}", value):
                strings.add(value)
        stack.extend(ast.iter_child_nodes(node))
    return sorted(paths), sorted(methods), sorted(strings)


def _is_check(call: ast.AST) -> bool:
    name = _dotted(call.func) if isinstance(call, ast.Call) else None
    last = (name or "").split(".")[-1]
    return last.startswith("assert") or name in ("raises", "pytest.raises")


def _asserted(body: list[ast.stmt]) -> list[str]:
    """Names that an assertion states something about, directly or through a local variable."""
    checked: list[ast.AST] = []
    given: dict[str, list[ast.AST]] = {}
    for top in body:
        for node in ast.walk(top):
            if isinstance(node, ast.Assert):
                checked.append(node.test)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                if any(_is_check(item.context_expr) for item in node.items):
                    checked += [*(item.context_expr for item in node.items), *node.body]
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for name in (n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)):
                    given.setdefault(name, []).append(node.value)
            elif _is_check(node):
                checked += [*node.args, *(item.value for item in node.keywords)]
    found: set[str] = set()
    while checked:
        for path in _refs([checked.pop()])[0]:
            found.add(path)
            checked += given.pop(path.split(".")[0], [])
    return sorted(found)


def _imports(tree: ast.AST) -> list[dict]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                out.append(
                    {
                        "module": name.name,
                        "name": None,
                        "level": 0,
                        "alias": name.asname or name.name.split(".")[0],
                        "whole": name.asname is not None,
                        "line": node.lineno,
                    }
                )
        elif isinstance(node, ast.ImportFrom):
            for name in node.names:
                out.append(
                    {
                        "module": node.module or "",
                        "name": name.name,
                        "level": node.level,
                        "alias": name.asname or name.name,
                        "whole": True,
                        "line": node.lineno,
                    }
                )
    return sorted(out, key=lambda r: (r["line"], r["module"], r["name"] or "", r["alias"]))


def extract(text: str) -> dict:
    if re.search(r"\r(?!\n)", text):
        raise PythonError("lone carriage return")  # Python counts it as a line, Git does not.
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        raise PythonError(type(error).__name__) from None
    lines = split_lines(text)
    items: list[dict] = []

    def add(
        kind: str, name: str, node: ast.AST, scope: tuple[str, ...], own: list[ast.AST],
        signature: list[ast.AST] | None = None,
    ):
        first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
        body = "\n".join(lines[first - 1 : node.end_lineno])
        paths, methods, strings = _refs(own)
        header = repr(_stable(own))
        items.append(
            {
                "kind": kind,
                "name": name,
                "scope": list(scope),
                "span": [first, node.end_lineno],
                "digest": _text(header if kind == "class" else body),
                "shape": _text(kind + repr(_stable(own, name))),
                "paths": paths,
                "methods": methods,
                "strings": strings,
                "asserts": _asserted(getattr(node, "body", [])) if signature is not None else [],
                "signature": _text(kind + repr(_stable(own if signature is None else signature))),
                "public": not any(part.startswith("_") for part in (*scope, name))
                or bool(re.fullmatch(r"__\w+__", name)),
            }
        )

    def visit(body: list[ast.stmt], scope: tuple[str, ...], in_class: bool):
        rest: list[ast.AST] = []
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(
                    "method" if in_class else "function",
                    node.name,
                    node,
                    scope,
                    [
                        node.args,
                        *node.decorator_list,
                        *node.body,
                        *([node.returns] if node.returns else []),
                    ],
                    [
                        node.args,
                        *node.decorator_list,
                        *([node.returns] if node.returns else []),
                    ],
                )
            elif isinstance(node, ast.ClassDef):
                own = [*node.bases, *node.keywords, *node.decorator_list]
                own += [
                    n
                    for n in node.body
                    if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                ]
                add("class", node.name, node, scope, own)
                visit(
                    [
                        n
                        for n in node.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    ],
                    (*scope, node.name),
                    True,
                )
            elif isinstance(node, (ast.If, ast.Try, ast.With)):
                blocks = [node.body, getattr(node, "orelse", []), getattr(node, "finalbody", [])]
                blocks += [h.body for h in getattr(node, "handlers", [])]
                for block in blocks:
                    rest += visit(block, scope, in_class)
                rest.append(node.test if isinstance(node, ast.If) else ast.Pass())
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        add(
                            "variable",
                            target.id,
                            node,
                            scope,
                            [n for n in ast.iter_child_nodes(node) if n is not target],
                        )
                    else:
                        rest.append(node)
            elif not isinstance(node, (ast.Import, ast.ImportFrom)):
                rest.append(node)
        return rest

    rest = visit(tree.body, (), False)
    paths, methods, strings = _refs(rest)
    top = repr(_stable(rest))
    return {
        "items": items,
        "imports": _imports(tree),
        "module": {
            "digest": _text(top),
            "lines": max(1, len(lines)),
            "paths": paths,
            "methods": methods,
            "strings": strings,
        },
    }
