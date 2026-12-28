"""Per-file facts: a pure function of path and blob, so safe to reuse by key."""

from __future__ import annotations

import re

from . import documents, manifests, python, rust
from .text import split_lines

EXTRACTOR = "repo-index-extract/4"
MAX_BYTES = 2_000_000
_VENDORED = re.compile(r"(^|/)(licenses?|vendor|third[_-]party|node_modules)/", re.I)
_TEXT = (".toml", ".txt", ".sh", ".cfg", ".ini", ".ld", ".s", ".S", ".csv", ".cff")


def classify(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if _VENDORED.search(path):
        return "vendored-notice"
    if name == "Cargo.toml":
        return "cargo-manifest"
    if name in ("Cargo.lock", "uv.lock"):
        return "lockfile"
    if name == "pyproject.toml":
        return "python-manifest"
    if re.fullmatch(r".*requirements.*\.txt", name):
        return "python-requirements"
    if path.startswith(".github/workflows/") and name.endswith((".yml", ".yaml")):
        return "workflow"
    for suffix, kind in (
        (".rs", "rust"),
        (".py", "python"),
        (".md", "markdown"),
        (".json", "json"),
    ):
        if name.endswith(suffix):
            return kind
    return "text" if name.endswith(_TEXT) else "other"


def extract(path: str, body: bytes) -> dict:
    """Facts for one blob, or a reason why there are none. Never raises on content."""
    kind = classify(path)
    skip = {"class": kind, "skipped": None, "data": None}
    if kind == "vendored-notice":
        return skip | {"skipped": "vendored-notice"}
    if len(body) > MAX_BYTES:
        return skip | {"skipped": "too-large"}
    if b"\0" in body[:8192]:
        return skip | {"skipped": "binary"}
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return skip | {"skipped": "not-utf-8"}
    if kind == "other" and text.startswith("#!"):
        kind = "python" if "python" in text.split("\n", 1)[0] else "text"
    if kind == "other":
        return skip | {"skipped": "unsupported-type"}
    try:
        data = {
            "rust": lambda: rust.extract(text),
            "python": lambda: python.extract(text),
            "cargo-manifest": lambda: manifests.cargo_toml(text),
            "lockfile": lambda: manifests.lock(text),
            "python-manifest": lambda: manifests.pyproject(text),
            "python-requirements": lambda: manifests.requirements(text),
            "workflow": lambda: documents.workflow(text),
            "markdown": lambda: documents.markdown(path, text),
            "json": lambda: documents.json_document(text),
            "text": lambda: {
                "mentions": documents.mentions(text),
                "lines": max(1, len(split_lines(text))),
            },
        }[kind]()
    except (
        rust.RustError,
        python.PythonError,
        manifests.ManifestError,
        documents.DocumentError,
    ) as error:
        return skip | {"class": kind, "skipped": f"parse-error:{error}"}
    except Exception as error:
        # Hostile or unmodelled input must surface as a gap, not stop the index.
        return skip | {"class": kind, "skipped": f"extractor-error:{type(error).__name__}"}
    return {"class": kind, "skipped": None, "data": data}
