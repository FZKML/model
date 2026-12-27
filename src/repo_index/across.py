"""Uses of one repository's Rust items by another, only where the pin names the indexed commit."""

from __future__ import annotations

import re
from collections import defaultdict

from fzkml_common import ContractError

from .index import Index, compare, dependents
from .link import AMBIGUOUS, RESOLVED, digest

_COMMIT = re.compile(r"[0-9a-f]{40}")
_HOLDERS = ("struct", "enum", "trait", "union", "type")
LIMITATIONS = (
    "Only Cargo git dependencies are followed.",
    "An item that a glob re-exports, or a macro makes, is reported as not found.",
    "An edge shows a textual reference, not that the code runs or is correct.",
)


def repository_of(url: str) -> str:
    """Host and path of a Git address, as repository ids are written."""
    address = re.sub(r"^(git\+)?[a-z+]+://([^/@]*@)?", "", url.lower())
    return re.split(r"[?#]", address)[0].rstrip("/").removesuffix(".git")


def _indexes(indexes: list[Index]) -> dict[str, Index]:
    found = {index.document["repository"]["id"]: index for index in indexes}
    if len(found) != len(indexes):
        raise ContractError("duplicate_repository")
    return found


def _locked(index: Index, name: str, source: str) -> set[str]:
    """Commits that the lock files of a repository record for a package."""
    return {
        row["source"].rpartition("#")[2]
        for row in index.document["dependencies"]
        if row["system"] == "cargo-lock"
        and row["name"] == name
        and row["source"]
        and row["source"].startswith("git+")
        and repository_of(row["source"]) == source
    }


def _pin(index: Index, target: Index, row: dict) -> dict:
    """A manifest that names a full commit pins it. Otherwise the lock file has to, alone."""
    repo = target.document["repository"]
    locked = _locked(index, row["name"], repo["id"])
    stated = row["rev"] if _COMMIT.fullmatch(row["rev"] or "") else None
    commits = locked | ({stated} if stated else set())
    if not commits or not all(_COMMIT.fullmatch(commit) for commit in commits):
        state, commit = "not_pinned", None
    elif len(commits) > 1:
        state, commit = "pins_disagree", None
    else:
        [commit] = commits
        state = "pinned_here" if commit == repo["commit"] else "pinned_elsewhere"
    chosen = {r["package"]: r["features"] for r in target.document["selection"]["features"]}
    return {
        "repository": index.document["repository"]["id"],
        "owner": row["owner"],
        "path": row["path"],
        "section": row["section"],
        "package": row["name"],
        "target": repo["id"],
        "commit": commit,
        "state": state,
        # Whether the target was indexed with the features this dependency asks for.
        "features_indexed": set(row["features"]) <= set(chosen.get(row["name"], ["default"])),
    }


def pins(indexes: list[Index]) -> list[dict]:
    """Every dependency from one of these repositories on another, and what it is pinned to."""
    known = _indexes(indexes)
    rows = [
        _pin(index, known[repository_of(row["source"])], row)
        for index in indexes
        for row in index.document["dependencies"]
        if row["system"] == "cargo" and row["source"] and repository_of(row["source"]) in known
    ]
    return sorted(rows, key=digest)


def _by_name(index: Index) -> dict[str, set[str]]:
    names = defaultdict(set)
    for key, symbol in index.symbols.items():
        if symbol["path"].endswith(".rs") and symbol["kind"] != "file":
            for name in (symbol["name"], *symbol["aliases"]):
                names[name].add(key)
    return names


def _packages(index: Index) -> list[tuple[str, str]]:
    """Folders of packages, the innermost first."""
    rows = [
        (s["path"].removesuffix("Cargo.toml"), s["name"])
        for s in index.symbols.values()
        if s["kind"] == "cargo-package"
    ]
    return sorted(rows, key=lambda row: (-len(row[0]), row))


def across(indexes: list[Index]) -> dict:
    """Edges from the uses in one repository to the definitions in another.

    A use whose pin does not name the indexed commit gets no edge. It is a gap with the reason.
    """
    known = _indexes(indexes)
    names = {repo: _by_name(index) for repo, index in known.items()}
    uses, gaps = [], []
    for index in indexes:
        folders = _packages(index)
        for key, symbol in sorted(index.symbols.items()):
            outward = index.outward.names.get(key, frozenset())
            if symbol["external"] != (digest(sorted(outward)) if outward else None):
                raise ContractError("outward_names_missing")
            owner = next((n for d, n in folders if symbol["path"].startswith(d)), None)
            for path in sorted(outward):
                for row, rest in _dependencies(index, known, owner, path):
                    target = known[repository_of(row["source"])]
                    pin = _pin(index, target, row)
                    entry = {"source": key, "name": path, "repository": pin["target"]}
                    if pin["state"] != "pinned_here":
                        gaps.append(entry | {"reason": pin["state"]})
                        continue
                    library = target.outward.libraries.get(row["name"])
                    found = _find(target, names[pin["target"]], library, rest)
                    if not found:
                        gaps.append(entry | {"reason": "not_found"})
                    for other in sorted(found):
                        active = target.symbols[other]["active"]
                        uses.append(
                            {
                                "source": key,
                                "target": other,
                                "name": path,
                                "confidence": RESOLVED if len(found) == 1 else AMBIGUOUS,
                                "active": active if pin["features_indexed"] else "unknown",
                            }
                        )
    return {
        "pins": pins(indexes),
        "uses": _distinct(uses),
        "gaps": _distinct(gaps),
        "limitations": list(LIMITATIONS),
    }


def _distinct(rows: list[dict]) -> list[dict]:
    """In a fixed order. A dependency listed for tests as well gives the same row twice."""
    return [row for _, row in sorted({digest(row): row for row in rows}.items())]


def _dependencies(index: Index, known: dict[str, Index], owner: str | None, path: str):
    """The declared dependencies that the first segment of a path may name."""
    head, _, rest = path.partition("::")
    for (package, alias), rows in index.outward.crates.items():
        for row in rows if package == owner else ():
            target = known.get(repository_of(row["source"])) if row["source"] else None
            if target is None:
                continue
            library = target.outward.libraries.get(row["name"]) if alias == row["name"] else None
            if head == (library or alias.replace("-", "_")):
                yield row, rest


def _find(target: Index, names: dict[str, set[str]], library: str | None, rest: str) -> set[str]:
    """The item, or for a member that is not listed the type that would hold it."""
    if library is None:
        return set()
    path = "::".join(filter(None, [library, rest]))
    if found := names.get(path):
        return found
    holder = names.get(path.rpartition("::")[0], set())
    return {key for key in holder if target.symbols[key]["kind"] in _HOLDERS}


def upgrade(old: Index, new: Index, users: list[Index]) -> dict:
    """What moving a pin from `old` to `new` puts at risk in the repositories that use it.

    `users` are linked against `old`, so only those pinned to that very commit are judged.
    """
    if old.document["repository"]["id"] != new.document["repository"]["id"]:
        raise ContractError("repository_mismatch")
    changes, linked = compare(old, new), across([old, *users])
    kinds = (
        "deleted",
        "changed",
        "activation_changed",
        "rebound",
        "invalidated",
        "possibly_invalidated",
    )
    rows, repo = [], old.document["repository"]["id"]
    for use in linked["uses"]:
        if use["target"] not in old.symbols:
            continue
        states = [kind for kind in kinds if use["target"] in changes[kind]]
        if use["target"] in changes["interface_changed"]:
            states.append("interface_changed")
        if states:
            rows.append(use | {"changes": states})
    reached = set()
    for index in users:
        seeds = {row["source"] for row in rows} & index.symbols.keys()
        reached |= dependents(index, seeds)
    return {
        "from": old.document["repository"]["commit"],
        "to": new.document["repository"]["commit"],
        "uses": rows,
        "dependents": sorted(reached),
        "gaps": [row for row in linked["gaps"] if row["repository"] == repo],
        "limitations": list(LIMITATIONS),
    }
