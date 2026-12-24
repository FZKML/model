"""Cargo and Python dependency metadata read as data."""

from __future__ import annotations

import re

import tomllib

from .text import split_lines


class ManifestError(ValueError):
    pass


def _load(text: str) -> dict:
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as error:
        raise ManifestError(type(error).__name__) from None


def _text(value) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ManifestError("wrong type")
    return value


def _texts(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ManifestError("wrong type")
    return value


def _flag(value) -> bool:
    if not isinstance(value, bool):
        raise ManifestError("wrong type")
    return value


def _dependency(name: str, value, section: str, target: str | None) -> dict:
    value = {"version": value} if isinstance(value, str) else value
    if not isinstance(value, dict):
        raise ManifestError("wrong type")
    return {
        "alias": name,
        "name": _text(value.get("package", name)),
        "section": section,
        "target": target,
        "version": _text(value.get("version")),
        "path": _text(value.get("path")),
        "git": _text(value.get("git")),
        "rev": _text(value.get("rev") or value.get("tag") or value.get("branch")),
        "features": sorted(_texts(value.get("features", []))),
        "default_features": _flag(value.get("default-features", True)),
        "optional": _flag(value.get("optional", False)),
        "workspace": _flag(value.get("workspace", False)),
    }


def cargo_toml(text: str) -> dict:
    data = _load(text)
    dependencies = []
    tables = [(data, None)] + sorted(data.get("target", {}).items(), key=lambda r: r[0])
    for table, target in [(tables[0][0], None)] + [(t, name) for name, t in tables[1:]]:
        for section in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, value in table.get(section, {}).items():
                dependencies.append(_dependency(name, value, section, target))
    workspace = data.get("workspace", {})
    package = data.get("package", {})
    targets = [{"kind": "lib", **data["lib"]}] if "lib" in data else []
    for kind in ("bin", "test", "example", "bench"):
        targets += [{"kind": kind, **row} for row in data.get(kind, [])]
    return {
        "package": _text(package.get("name")),
        "version": package.get("version") if isinstance(package.get("version"), str) else None,
        "features": {k: sorted(_texts(v)) for k, v in data.get("features", {}).items()},
        "dependencies": sorted(
            dependencies, key=lambda d: (d["section"], d["alias"], d["target"] or "")
        ),
        "workspace_dependencies": [
            _dependency(name, value, "workspace", None)
            for name, value in sorted(workspace.get("dependencies", {}).items())
        ],
        "members": _texts(workspace.get("members", [])),
        "targets": [
            {"kind": t["kind"], "name": _text(t.get("name")), "path": _text(t.get("path"))}
            for t in targets
        ],
    }


def lock(text: str) -> dict:
    """Cargo.lock and uv.lock share the [[package]] name/version layout."""
    rows = []
    for package in _load(text).get("package", []):
        source = package.get("source")
        if isinstance(source, dict):
            source = next((f"{k}+{v}" for k, v in sorted(source.items())), None)
        rows.append(
            {
                "name": _text(package.get("name")),
                "version": _text(package.get("version")),
                "source": _text(source),
                "checksum": _text(package.get("checksum")),
            }
        )
    return {"packages": sorted(rows, key=lambda r: (r["name"] or "", r["version"] or ""))}


_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([^;#\\]*)")


def _requirement(text: str, section: str) -> dict | None:
    match = _REQUIREMENT.match(text)
    if not match:
        return None
    return {
        "name": re.sub(r"[-_.]+", "-", match[1]).lower(),
        "version": match[3].strip() or None,
        "section": section,
    }


def pyproject(text: str) -> dict:
    data = _load(text)
    project, rows = data.get("project", {}), []
    groups = {
        "dependencies": project.get("dependencies", []),
        "build": data.get("build-system", {}).get("requires", []),
    }
    groups |= {f"extra:{k}": v for k, v in project.get("optional-dependencies", {}).items()}
    groups |= {f"group:{k}": v for k, v in data.get("dependency-groups", {}).items()}
    for section, values in sorted(groups.items()):
        rows += [_requirement(v, section) for v in values if isinstance(v, str)]
    maturin = data.get("tool", {}).get("maturin", {})
    return {
        "project": _text(project.get("name")),
        "version": _text(project.get("version")),
        "requires_python": _text(project.get("requires-python")),
        "dependencies": sorted((r for r in rows if r), key=lambda r: (r["section"], r["name"])),
        "maturin": {
            "manifest": _text(maturin.get("manifest-path", "Cargo.toml")),
            "module": _text(maturin.get("module-name")),
            "features": sorted(_texts(maturin.get("features", []))),
        }
        if maturin
        else None,
    }


def requirements(text: str) -> dict:
    rows = [_requirement(line, "requirements") for line in split_lines(text) if line[:1].isalnum()]
    return {"dependencies": sorted((r for r in rows if r), key=lambda r: r["name"])}
