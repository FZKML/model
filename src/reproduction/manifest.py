"""What a manifest leaves open, and what differs between two of them."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from fzkml_common import ContractError, validate

Payload = dict[str, Any]
MANIFEST = "environment/manifest-1.0.0.json"


def _unique(items: list[Any]) -> bool:
    return len(set(items)) == len(items)


def check(manifest: Payload) -> None:
    versioned = isinstance(manifest, dict) and manifest.get("schema_version") == "1.1.0"
    schema = "environment/manifest-1.1.0.json" if versioned else MANIFEST
    validate(manifest, schema)
    repositories = [item["repository"] for item in manifest["repositories"]]
    if not _unique(repositories):
        raise ContractError("duplicate_id")
    if any(item["repository"] not in repositories for item in manifest["dependencies"]):
        raise ContractError("unknown_repository")
    if not _unique([item["purpose"] for item in manifest["randomness"] or ()]):
        raise ContractError("duplicate_id")
    if not _unique([(item["id"], (item["split"] or {}).get("name")) for item in manifest["inputs"] or ()]):
        raise ContractError("duplicate_id")


def missing(manifest: Payload) -> list[str]:
    """Why this manifest cannot support a comparison. Empty means that nothing was found."""
    check(manifest)
    found = {
        f"{field}_not_recorded"
        for field in ("flags", "target", "runtime", "image", "hardware", "randomness", "inputs", "command")
        if manifest[field] is None
    }
    for item in manifest["repositories"]:
        if not item["clean"]:
            found.add("source_not_clean")
        if not item["toolchains"] or any(tool["digest"] is None for tool in item["toolchains"]):
            found.add("toolchain_not_pinned")
        if not item["locks"]:
            found.add("lock_missing")
    if any(item["seed"] is None for item in manifest["randomness"] or ()):
        found.add("seed_missing")
    if any(item["split"] is None for item in manifest["inputs"] or ()):
        found.add("split_not_recorded")
    if binding := manifest.get("experiment"):
        seeds = {row["purpose"]: row["seed"] for row in manifest["randomness"] or ()}
        if seeds != {f"seed_{index}": seed for index, seed in enumerate(binding["seeds"])}:
            found.add("experiment_seeds_mismatch")
        for split in ("train", "holdout"):
            expected = binding[split]
            split_name = "test" if split == "holdout" else split
            if not any(row["digest"] == expected and row["split"] == {"name": split_name, "digest": expected}
                       for row in manifest["inputs"] or ()):
                found.add("experiment_split_mismatch")
        if binding["installed_dependencies"] is None:
            found.add("installed_dependencies_unrecorded")
    locked: dict[tuple[str, str], set[str]] = defaultdict(set)
    observed: dict[tuple[str, str], set[str]] = defaultdict(set)
    for item in manifest["dependencies"]:
        locked[item["name"], item["locked"]["version"]].add(item["locked"]["digest"])
        if item["observed"] is None:
            found.add("dependency_not_observed")
            continue
        observed[item["name"], item["observed"]["version"]].add(item["observed"]["digest"])
        if item["observed"] != item["locked"]:
            found.add("dependency_differs_from_lock")
    # Two versions side by side are normal. One installed version with two contents is not.
    if any(len(digests) > 1 for digests in observed.values()):
        found.add("dependency_versions_inconsistent")
    # A lock may hold one version from two sources and leave the choice to the platform.
    if any(len(digests) > 1 and key not in observed for key, digests in locked.items()):
        found.add("locked_content_depends_on_platform")
    return sorted(found)


def _view(manifest: Payload) -> dict[str, Any]:
    def ordered(items: Any, *keys: str) -> Any:
        return None if items is None else sorted(items, key=lambda item: [str(item[key]) for key in keys])

    repositories = ordered(manifest["repositories"], "repository")
    return {
        "source": [[r["repository"], r["commit"], r["tree"], r["clean"]] for r in repositories],
        "toolchain": [[r["repository"], ordered(r["toolchains"], "id")] for r in repositories],
        "dependencies": [
            [[r["repository"], ordered(r["locks"], "path")] for r in repositories],
            ordered(manifest["dependencies"], "repository", "name", "locked"),
        ],
        "randomness": ordered(manifest["randomness"], "purpose"),
        "inputs": ordered(manifest["inputs"], "id", "split"),
        "experiment": manifest.get("experiment"),
        "target": manifest["target"]
        and {**manifest["target"], "features": sorted(manifest["target"]["features"])},
        # The order of flags and of command words can matter, so it is kept.
        **{field: manifest[field] for field in ("flags", "runtime", "image", "hardware", "command")},
    }


def differences(left: Payload, right: Payload) -> list[str]:
    check(left)
    check(right)
    one, two = _view(left), _view(right)
    return sorted(field for field in one if one[field] != two[field])
