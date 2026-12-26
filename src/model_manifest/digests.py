"""Digests over groups of components, and over everything that changes behaviour."""

from typing import Any

from fzkml_common import ContractError, canonical, sha256

_DOMAIN = b"fzkml.model.v1\n"
_TOKENIZER = ("merges", "tokenizer", "vocabulary")
_SETTINGS = ("chat_template", "generation_config", "tokenizer_config")

Manifest = dict[str, Any]


def _digest(value: Any) -> str:
    return sha256(_DOMAIN + canonical(value))


def component(manifest: Manifest, name: str) -> dict[str, Any]:
    for item in manifest["components"]:
        if item["name"] == name:
            found: dict[str, Any] = item
            return found
    raise ContractError("missing_component")


def component_digest(manifest: Manifest, roles: tuple[str, ...]) -> str:
    """Digest of all components with these roles. File names do not matter."""
    return _digest(sorted(
        [item["role"], item["shard"]["index"] if item["shard"] else 0,
         item["artifact_digest"], item["format"]]
        for item in manifest["components"] if item["role"] in roles
    ))


def weights_digest(manifest: Manifest) -> str:
    """Digest of the shards and, if there is one, the index that maps tensors to them.

    An index selects shards by file name, so with an index the names count too.
    """
    items = manifest["components"]
    index = [item["artifact_digest"] for item in items if item["role"] == "weights_index"]
    return _digest({
        "index": index,
        "shards": sorted(
            [item["shard"]["index"] if item["shard"] else 0, item["artifact_digest"],
             item["format"], item["name"] if index else None]
            for item in items if item["role"] == "weights"
        ),
    })


def tokenizer_digest(manifest: Manifest) -> str:
    return component_digest(manifest, _TOKENIZER)


def _parts(manifest: Manifest) -> dict[str, Any]:
    """Every part that can change what the model outputs."""
    quantization = manifest["quantization"]
    # Which module a file configures is told by its name, so here names count.
    modules = sorted(
        [item["name"], item["artifact_digest"]] for item in manifest["components"] if item["role"] == "module_config"
    )
    return {
        # Left out when empty, so that builds without such files keep their digest.
        **({"modules": modules} if modules else {}),
        "weights": weights_digest(manifest),
        "config": component_digest(manifest, ("config",)),
        "tokenizer": tokenizer_digest(manifest),
        "settings": component_digest(manifest, _SETTINGS),
        "runtime": component_digest(manifest, ("runtime",)),
        "quantization": quantization and {
            **quantization, "quantizer": component(manifest, quantization["quantizer"])["artifact_digest"],
        },
        # In order: applying the same adapters in another order is another model.
        "adapters": [
            {**item, "weights": component(manifest, item["weights"])["artifact_digest"],
             "config": component(manifest, item["config"])["artifact_digest"]}
            for item in manifest["adapters"]
        ],
    }


def build_digest(manifest: Manifest) -> str:
    """Identity of a build for qualification. Documentation changes leave it alone."""
    return _digest(_parts(manifest))


def differences(left: Manifest, right: Manifest) -> list[str]:
    """Names of the parts that differ between two builds."""
    first, second = _parts(left), _parts(right)
    return sorted(name for name in first | second if first.get(name) != second.get(name))
