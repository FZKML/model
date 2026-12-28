"""Which small model comes first for each kind of work, when a larger one is worth trying, and what each would need (#39).

A matrix of proposals. The memory comes from the publishers' own configuration files, so it is calculated and not measured.
Nothing here can approve, fetch or route to a model.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, load, loads, verify
from model_manifest import check_bytes
from observability.capacity import LAYOUT, cache_bytes, describe

from .portfolio import CAPABILITIES, ROOT

AREAS = (
    "general_reasoning", "rust_systems_engineering", "cryptographic_research", "mathematical_reasoning",
    "formal_methods_assistance", "semantic_embeddings", "reranking", "engineering_repair",
)
_DTYPES = {"bfloat16": "bf16", "float16": "f16", "float32": "f32"}
_PLAIN = {"llama", "qwen2", "qwen3", "qwen3_moe"}
"""Architectures in which every layer keeps keys and values for every token."""
_MISSING = {"value": None, "basis": "missing"}


def choices() -> dict[str, Any]:
    value: dict[str, Any] = loads((ROOT / "choices.json").read_bytes())
    return value


def layouts() -> dict[str, Record]:
    """What each recorded model needs in memory, as far as its publisher says."""
    return {path.stem: load(path.read_bytes()) for path in sorted((ROOT / "layouts").glob("*.json"))}


def builds() -> dict[str, Record]:
    """Published quantized files of the recorded models."""
    return {path.stem: load(path.read_bytes()) for path in sorted((ROOT / "builds").glob("*.json"))}


def check(
    book: Mapping[str, Any], portfolio: Mapping[str, Any], needs: Mapping[str, Record], files: Mapping[str, Record],
) -> None:
    """Refuse a matrix that decides something, skips an area, or offers a larger model without saying when."""
    if (book["status"], book["selected"]) != ("PROPOSAL", None):
        raise ContractError("not_a_proposal")
    if tuple(item["id"] for item in book["areas"]) != AREAS:
        raise ContractError("areas_not_covered")
    if not {"wins_matched_trial", "fits_measured_host"} <= set(book["always"]) <= book["conditions"].keys():
        raise ContractError("no_condition")
    models = portfolio["models"]
    if set(needs) != set(models):
        raise ContractError("layout_missing")
    for item in book["areas"]:
        named = [name for name in (item["small"], *item["larger"]) if name is not None]
        if not set(named) <= models.keys():
            raise ContractError("unknown_candidate")
        if any(item["role"] not in models[name]["roles"] for name in named):
            raise ContractError("candidate_does_not_fit")
        if not item["without_model"] or not item["settled_by"]:
            raise ContractError("no_baseline")
        if not set(item["capabilities"]) <= set(CAPABILITIES) or not item["capabilities"]:
            raise ContractError("unknown_scope")
        if not item["larger_when"] or not set(item["larger_when"]) <= book["conditions"].keys() - set(book["always"]):
            raise ContractError("no_condition")
        if item["small"] is None and item["larger"]:
            raise ContractError("no_baseline")
        # "Larger" by what has to be loaded, not by its name.
        if any(weights(needs[name]) <= weights(needs[item["small"]]) for name in item["larger"]):
            raise ContractError("not_larger")
    if book["builds"].keys() != files.keys() or not {build["of"] for build in book["builds"].values()} <= models.keys():
        raise ContractError("unknown_candidate")
    for name, build in book["builds"].items():
        listed = {file["path"]: file["size"] for file in files[name]["payload"]["files"]}
        for part in build["files"].values():
            if sum(size for path, size in listed.items() if path.startswith(part["prefix"])) != part["bytes"]:
                raise ContractError("size_mismatch")


def model_layout(name: str, candidate: Record, config: bytes, *, created_at: str) -> Record:
    """The memory layout that a configuration file implies. ``config`` must be the file that the candidate lists.

    An architecture this function does not know keeps its cache unknown. So does whatever depends on the engine.
    """
    check_bytes(candidate, "config.json", config)
    said = json.loads(config)
    body = candidate["payload"]
    sizes = [item["size"] for item in body["files"] if item["role"] == "weights"]
    empty = {"ram_bytes": _MISSING, "accelerator_bytes": _MISSING}
    groups = _groups(said)
    return describe(LAYOUT, name, {
        "synthetic": False, "build": None, "runtime": None, "precision": _DTYPES.get(said.get("torch_dtype") or said.get("dtype")),
        "placement": None, "context_tokens": said.get("max_position_embeddings"),
        "weights_bytes": {"value": sum(sizes), "basis": "stated"} if sizes else _MISSING, "mapped_bytes": _MISSING,
        "runtime_bytes": empty, "temporary_bytes": empty, "activation_bytes_per_token": _MISSING,
        # Sixteen bits for each number, and no rounding to blocks: the least that an engine could hold.
        "cache": groups and {"block_tokens": 1, "row_block": {"elements": 1, "bytes": 2}, "groups": groups},
    }, created_at=created_at, policy_epoch=0)


def _groups(said: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    layers, heads = said.get("num_hidden_layers"), said.get("num_attention_heads")
    size = said.get("head_dim") or (said["hidden_size"] // heads if heads and said.get("hidden_size") else None)
    rows: dict[str, Any] = {
        "kind": "attention", "kv_heads": said.get("num_key_value_heads") or heads, "head_dim": size,
        "window": said.get("sliding_window") if said.get("use_sliding_window") else None, "window_known": True,
    }
    if said.get("model_type") in _PLAIN:
        return [{**rows, "layers": layers}]
    if said.get("model_type") == "qwen3_next" and layers and said.get("full_attention_interval"):
        full = layers // said["full_attention_interval"]
        # The other layers keep a fixed state. Its size depends on the engine, so nobody has stated it.
        return [{**rows, "layers": full}, {"kind": "state", "layers": layers - full, "bytes_per_sequence": _MISSING}]
    return None


def weights(layout: Record) -> int:
    value = layout["payload"]["weights_bytes"]["value"]
    if value is None:
        raise ContractError("size_unknown")
    return int(value)


def least_cache(layout: Record, tokens: int, sequences: int) -> int:
    """The least that keys and values take. State of unknown size is left out, so the real amount is higher."""
    verify(layout)
    cache = layout["payload"]["cache"]
    if cache is None or min(tokens, sequences) < 1:
        raise ContractError("layout_unknown")
    if tokens > layout["payload"]["context_tokens"]:
        raise ContractError("context_exceeded")
    known = [item for item in cache["groups"] if item["kind"] == "attention"]
    return sequences * cache_bytes({**cache, "groups": known}, tokens)


def table(needs: Mapping[str, Record]) -> list[str]:
    """The memory table of the documentation, one line for each model."""
    lines = []
    for name, layout in needs.items():
        cells = [f"{weights(layout) / 1e9:.1f}"]
        for tokens, sequences in ((2048, 1), (8192, 4), (32768, 1), (32768, 8)):
            cells.append(f"{least_cache(layout, tokens, sequences) / 1e9:.1f}")
        state = sum(item["layers"] for item in layout["payload"]["cache"]["groups"] if item["kind"] == "state")
        lines.append(f"| `{name}` | {' | '.join(cells)} | {f'Fixed state of {state} layers' if state else 'Nothing'} |")
    return lines
