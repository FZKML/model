"""What a run would have to write down, so that someone else can make it again. Digests and names, never content."""

from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, canonical, sha256

from .split import Item, _plain
from .study import _ADAPTER_PINS, _PINS, TRAINED, assignment_digest

_FILES = {"adapter_model.safetensors", "adapter_config.json"}


def lineage(items: Iterable[Item]) -> dict[str, Any]:
    """Where each item came from, under which rights, and who reviewed it. A sketch appears only as its digest."""
    rows = {item["id"]: _plain(item) for item in items}
    listed = []
    for name in sorted(rows):
        row = dict(rows[name])
        row["sketch_sha256"] = sha256(canonical(row.pop("sketch")))
        listed.append(row)
    return {"schema_version": "1.0.0", "items_sha256": items_digest(rows.values()), "items": listed}


def items_digest(items: Iterable[Item]) -> str:
    """The same digest that ``compile_split`` puts into a split."""
    return sha256(canonical(sorted((_plain(item) for item in items), key=lambda row: str(row["id"]))))


def study_digest(study: Mapping[str, Any]) -> str:
    return sha256(canonical(study))


def adapter_manifest(
    name: str, *, study: Mapping[str, Any], split: Mapping[str, Any], arm: str, seed: int, items: Iterable[Item],
    files: Mapping[str, str], used: Mapping[str, int], parent: str | None = None,
) -> dict[str, Any]:
    """The manifest of an adapter that such a study would make. ``synthetic`` is fixed, because none was made."""
    plan = next((row for row in study["arms"] if row["arm"] == arm), None)
    if plan is None or arm not in TRAINED:
        raise ContractError("arm_not_trained")
    trained = {item["id"]: item["content_sha256"] for item in items}
    body = {
        "schema_version": "1.0.0", "synthetic": True, "name": name, "arm": arm, "seed": seed, "parent": parent,
        "study_sha256": study_digest(study), "items_sha256": split["items_sha256"],
        **{pin: plan[pin] for pin in (*_PINS, *_ADAPTER_PINS)},
        "trained_on": [{"id": key, "content_sha256": trained[key]} for key in sorted(trained)],
        "format": study["adapter_format"], "files": [{"path": path, "sha256": files[path]} for path in sorted(files)],
        "used": dict(used), "frozen_baseline": study["frozen_baseline"], "qualification": None,
    }
    return {**body, "build_sha256": sha256(canonical(body))}


def adapter_problems(adapter: Mapping[str, Any], study: Mapping[str, Any], split: Mapping[str, Any], items: Iterable[Item]) -> list[str]:
    """Everything in which the adapter differs from what was planned."""
    found = set()
    if adapter.get("synthetic") is not True:
        found.add("adapter_not_synthetic")
    if adapter.get("qualification") is not None:
        found.add("unexpected_qualification")
    body = {key: value for key, value in adapter.items() if key != "build_sha256"}
    if sha256(canonical(body)) != adapter["build_sha256"]:
        found.add("build_mismatch")
    if adapter["study_sha256"] != study_digest(study) or not adapter["items_sha256"] == study["split"] == split["items_sha256"]:
        found.add("plan_mismatch")
    if "split_assignment" in study and study["split_assignment"] != assignment_digest(split):
        found.add("split_assignment_mismatch")
    plan = next((row for row in study["arms"] if row["arm"] == adapter["arm"]), {})
    found |= {f"pin_mismatch:{pin}" for pin in (*_PINS, *_ADAPTER_PINS) if pin not in plan or adapter[pin] != plan[pin]}
    if adapter["seed"] not in study["seeds"]:
        found.add("seed_not_planned")
    known = {item["id"]: item["content_sha256"] for item in items}
    for row in adapter["trained_on"]:
        if known.get(row["id"]) != row["content_sha256"]:
            found.add("trained_on_unknown_item")
        elif row["id"] in split["test"] or row["id"] in split["validation"]:
            found.add("trained_on_held_item")
        elif row["id"] not in split["train"]:
            found.add("trained_on_excluded_item")
    if not adapter["trained_on"]:
        found.add("trained_on_nothing")
    if adapter["format"] != "safetensors" or {row["path"] for row in adapter["files"]} != _FILES:
        found.add("unexpected_files")
    for name, most in study["budget"].items():
        if most is None or adapter["used"].get(name) is None:
            found.add(f"budget_unknown:{name}")
        elif adapter["used"][name] > most:
            found.add(f"budget_exceeded:{name}")
    if adapter["frozen_baseline"] is None or adapter["frozen_baseline"] != study["frozen_baseline"]:
        found.add("rollback_missing")
    return sorted(found)
