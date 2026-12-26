"""What the reviewed code is built from, and when an earlier review stops applying.

An unsafe block can stay the same while the safe code it relies on, a feature, a linker script or
the compiler changes. So a review belongs to a build context, and lapses with it.
"""

import posixpath
import tomllib
from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, verify

from .assess import belongs

_ACTOR = {"id": "tool:unsafe-index", "role": "producer"}
_ASSEMBLY = (".s", ".asm", ".inc")
_LINKER = (".ld", ".lds", ".x")
# A change of one of these in a package, and what it is called.
_OWNED = {
    "assembly": "assembly_changed", "build_script": "build_script_changed",
    "included": "included_file_changed", "linker_script": "linker_script_changed",
    "manifest": "manifest_changed", "rust": "package_source_changed",
}
# The same for every package at once.
_SHARED = {
    "cargo_config": "cargo_config_changed", "lockfile": "lockfile_changed",
    "manifest": "workspace_manifest_changed", "rust": "unowned_source_changed",
    "toolchain": "toolchain_changed",
}


def _role(path: str, included: frozenset[str]) -> str | None:
    folder, name = posixpath.split(path)
    if ".cargo" in folder.split("/"):
        return "cargo_config"
    fixed = {"Cargo.toml": "manifest", "Cargo.lock": "lockfile", "rust-toolchain": "toolchain",
             "rust-toolchain.toml": "toolchain", "build.rs": "build_script"}
    if name in fixed:
        return fixed[name]
    ending = posixpath.splitext(name)[1].lower()
    if ending == ".rs":
        return "rust"
    if ending in _ASSEMBLY:
        return "assembly"
    if ending in _LINKER:
        return "linker_script"
    return "included" if path in included else None


def _dependencies(manifest: Mapping[str, Any]) -> Iterable[tuple[str, Any]]:
    tables = [manifest, *manifest.get("target", {}).values()]
    for table in tables:
        for key in ("dependencies", "dev-dependencies", "build-dependencies"):
            yield from table.get(key, {}).items()


def _at(folder: str, path: str) -> str:
    joined = posixpath.normpath(posixpath.join(folder, path))
    return "" if joined == "." else joined


def _owner(path: str, roots: Mapping[str, str]) -> str | None:
    """The package whose folder is the closest one around a path."""
    folder = posixpath.dirname(path)
    while True:
        if folder in roots:
            return roots[folder]
        if not folder:
            return None
        folder = posixpath.dirname(folder)


def context(
    index: Record, files: Mapping[str, tuple[str, bytes]], *, profile: str,
    features: Mapping[str, Iterable[str]], created_at: str, rustflags: Iterable[str] = (),
    links: Iterable[str] = (),
) -> Record:
    """Bind an inventory to everything in the commit that decides how its sites are built.

    ``files`` is the whole commit. ``links`` are its links and submodules, which are not followed.
    ``features`` names the enabled features for each package, as the build command resolves them.
    ``rustflags`` are flags from outside the repository, such as an environment variable.
    Anything that cannot be read is listed in ``unresolved``, and no review survives that.
    """
    verify(index)
    if index["envelope"]["kind"] != "unsafe.inventory":
        raise ContractError("unknown_kind")
    body = index["payload"]
    for item in body["files"]:
        if files.get(item["path"], ("",))[0] != item["blob"]:
            raise ContractError("context_mismatch")
    if {path for path in files if path.endswith(".rs")} - {item["path"] for item in body["files"]}:
        raise ContractError("context_mismatch")
    unresolved = {(path, "unreadable_source") for path in body["unreadable"]}
    unresolved |= {(path, "link_or_submodule") for path in links}
    manifests: dict[str, dict[str, Any]] = {}
    for path, (_, data) in files.items():
        if posixpath.basename(path) == "Cargo.toml":
            try:
                manifests[posixpath.dirname(path)] = tomllib.loads(data.decode("utf-8"))
            except (tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError):
                unresolved.add((path, "unreadable_manifest"))
    roots: dict[str, str] = {}
    depends: dict[str, set[str]] = {}
    scripts: set[str] = set()
    known_features: dict[str, set[str]] = {}
    shared: Mapping[str, Any] = {}
    try:
        shared = manifests.get("", {}).get("workspace", {}).get("dependencies", {})
        for folder, manifest in manifests.items():
            if "package" not in manifest:
                continue
            name = manifest["package"]["name"]
            if name in roots.values():
                unresolved.add((posixpath.join(folder, "Cargo.toml"), "duplicate_package"))
            roots[folder] = name
            known_features[name] = {*manifest.get("features", {}), "default"}
            build = manifest["package"].get("build")
            if isinstance(build, str):
                scripts.add(_at(folder, build))
        for folder, name in roots.items():
            depends.setdefault(name, set())
            for alias, entry in _dependencies(manifests[folder]):
                base = folder
                if isinstance(entry, dict) and entry.get("workspace") is True:
                    entry, base = shared.get(alias), ""
                    if entry is None:
                        unresolved.add((posixpath.join(folder, "Cargo.toml"), "unknown_dependency"))
                if isinstance(entry, dict) and "path" in entry:
                    target = roots.get(_at(base, entry["path"]))
                    if target is None:
                        unresolved.add((posixpath.join(folder, "Cargo.toml"), "unknown_dependency"))
                    else:
                        depends[name].add(target)
                if isinstance(entry, dict) and isinstance(entry.get("optional"), bool):
                    known_features[name].add(alias)
    except (AttributeError, KeyError, TypeError):
        raise ContractError("unreadable_manifest") from None
    wanted = {name: sorted(set(enabled)) for name, enabled in features.items()}
    for name, enabled in wanted.items():
        if name not in depends:
            raise ContractError("unknown_package")
        if not set(enabled) <= known_features[name]:
            raise ContractError("unknown_feature")
    for folder, name in roots.items():
        if known_features[name] != {"default"} and name not in wanted:
            unresolved.add((posixpath.join(folder, "Cargo.toml"), "features_not_stated"))
    included = frozenset(item["path"] for item in body["files"] if not item["path"].endswith(".rs"))
    inputs = []
    for path, (blob, _) in sorted(files.items()):
        role = "build_script" if path in scripts else _role(path, included)
        if role is not None:
            inputs.append({"path": path, "blob": blob, "role": role, "package": _owner(path, roots)})
    return seal(
        kind="unsafe.context", subject_id=f"{index['envelope']['subject']['id']}:context",
        payload={
            "schema_version": "1.0.0", "repository": body["repository"], "commit": body["commit"],
            "tree": body["tree"], "inventory": index["envelope"]["digest"],
            "build": {
                "triple": body["target"]["triple"], "profile": profile, "rustflags": list(rustflags),
                "features": [{"package": name, "enabled": wanted[name]} for name in sorted(wanted)],
            },
            "packages": [{"name": name, "root": folder, "depends_on": sorted(depends[name])}
                         for folder, name in sorted(roots.items())],
            "inputs": inputs,
            "unresolved": [{"path": path, "reason": reason} for path, reason in sorted(unresolved)],
        },
        purpose="evidence", actor=_ACTOR, policy_epoch=0, created_at=created_at,
        inputs=[reference("inventory", index)], outcome="NO_DECISION",
        reasons=["context_only", *(["context_incomplete"] if unresolved else [])],
        invalidated_by=["configuration_changed", "source_commit_changed", "target_changed"],
    )


def _reach(name: str, packages: Mapping[str, Mapping[str, Any]]) -> set[str]:
    """A package and every local one it is built with."""
    found, todo = set(), [name]
    while todo:
        here = todo.pop()
        if here not in found:
            found.add(here)
            todo += packages[here]["depends_on"] if here in packages else []
    return found


Pair = tuple[Record, Record]
"""An inventory and the context it was built in."""


def causes(before: Pair, after: Pair, sites: Iterable[str]) -> dict[str, list[str]]:
    """For each site known before: why what was said about it no longer applies. Empty means it does."""
    for index, build in (before, after):
        verify(index)
        belongs(build, index)
    (old_index, old_build), (new_index, new_build) = before, after
    a, b = old_index["payload"], new_index["payload"]
    old, new = old_build["payload"], new_build["payload"]
    if a["repository"] != b["repository"]:
        raise ContractError("repository_mismatch")
    everywhere = {
        name for name, changed in (
            ("target_changed", a["target"]["triple"] != b["target"]["triple"]),
            ("cfg_changed", a["target"]["cfg"] != b["target"]["cfg"]),
            ("profile_changed", old["build"]["profile"] != new["build"]["profile"]),
            ("rustflags_changed", old["build"]["rustflags"] != new["build"]["rustflags"]),
            ("context_incomplete", bool(old["unresolved"] or new["unresolved"])),
        ) if changed
    }
    # Both ends of a changed file count, so one that was added, removed or given away does too.
    was, now = ({(item["path"], item["blob"], item["role"], item["package"]) for item in body["inputs"]}
                for body in (old, new))
    owned: dict[str, set[tuple[str, str]]] = {}
    for path, _, role, package in was ^ now:
        if package is None or role in ("cargo_config", "lockfile", "toolchain"):
            everywhere.add(_SHARED.get(role) or _OWNED[role])
        else:
            owned.setdefault(package, set()).add((path, role))
    enabled, enabled_now = ({item["package"]: item["enabled"] for item in body["build"]["features"]}
                            for body in (old, new))
    packages = {item["name"]: item for item in old["packages"]}
    packages_now = {item["name"]: item for item in new["packages"]}
    roots = {item["root"]: item["name"] for item in old["packages"]}
    known = {site["id"]: site for site in a["sites"]}
    # One that is not compiled any more is gone as far as this build is concerned.
    present = {site["id"] for site in b["sites"] if site["active"] != "NO"}
    result = {}
    for name in sites:
        if name not in known:
            raise ContractError("unknown_site")
        why = set(everywhere)
        if name not in present:
            why.add("site_changed")
        path = known[name]["path"]
        package = _owner(path, roots)
        if package is not None:
            for changed, role in owned.get(package, ()):
                why.add("source_file_changed" if changed == path else _OWNED[role])
            reach = _reach(package, packages) | _reach(package, packages_now)
            if any(other in owned for other in reach - {package}):
                why.add("dependency_changed")
            if any(enabled.get(other) != enabled_now.get(other) for other in reach):
                why.add("features_changed")
        result[name] = sorted(why)
    return result


def standing(review: Record, reviewed: Pair, current: Pair, *, created_at: str) -> Record:
    """Whether an earlier review still describes what is built now.

    This compares inputs only. Whether the review counted when it was made is ``assess``'s answer,
    so the outcome here is never PASS.
    """
    verify(review)
    if review["envelope"]["kind"] != "unsafe.review":
        raise ContractError("unknown_kind")
    body = review["payload"]
    if "context" not in body:
        raise ContractError("scope_not_named")
    if body["context"] != reviewed[1]["envelope"]["digest"] or body["head"] != reviewed[0]["payload"]["commit"]:
        raise ContractError("context_mismatch")
    # A site that the reviewed change removed was never part of the build that followed.
    there = {site["id"] for site in reviewed[0]["payload"]["sites"]}
    found = causes(reviewed, current, [site for site in body["sites"] if site in there])
    lapsed = [{"site": site, "causes": why} for site, why in sorted(found.items()) if why]
    return seal(
        kind="unsafe.standing", subject_id=f"{review['envelope']['subject']['id']}:standing",
        payload={
            "schema_version": "1.0.0", "review": review["envelope"]["digest"],
            "repository": current[0]["payload"]["repository"], "reviewed": body["head"],
            "current": current[0]["payload"]["commit"],
            "still_applies": sorted(site for site, why in found.items() if not why), "lapsed": lapsed,
        },
        purpose="evidence", actor=_ACTOR, policy_epoch=0, created_at=created_at,
        inputs=[reference("review", review), reference("reviewed_context", reviewed[1]),
                reference("current_context", current[1])],
        outcome="NO_DECISION",
        reasons=["review_lapsed" if lapsed else "review_still_applies" if found else "no_site_left"],
        invalidated_by=["configuration_changed", "review_withdrawn", "source_commit_changed"],
    )
