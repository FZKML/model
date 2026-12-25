"""What a publisher says about a model or runtime, before anyone may fetch it.

A candidate record is made from public metadata only. It names one exact revision and every file in it, so
that rights (#9) and acquisition (#10) decide about something definite. It approves nothing, and nothing in
it has been checked against the files themselves.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Any

from fzkml_common import ContractError, Record, seal, sha256, verify

from .containers import check_name
from .verify import _ONE as REQUIRED

KIND = "model.candidate"
_FIXED = {
    "config.json": ("config", "json"), "generation_config.json": ("generation_config", "json"),
    "chat_template.jinja": ("chat_template", "text"), "tokenizer.json": ("tokenizer", "json"),
    "vocab.json": ("vocabulary", "json"), "merges.txt": ("merges", "text"), "README.md": ("model_card", "markdown"),
    "model.safetensors.index.json": ("weights_index", "json"),
    "tokenizer_config.json": ("tokenizer_config", "json"),
}
_LICENSE = re.compile(r"(?:LICEN[CS]E|COPYING)(?:\.(?:txt|md))?\Z", re.IGNORECASE)
_MODULES = re.compile(r"(?:config_sentence_transformers|modules|sentence_\w+_config|\d+_\w+/config)\.json\Z")
"""Settings of the layers that sentence-transformers adds, such as pooling. They change every vector."""
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")


def model_candidate(metadata: bytes, *, observed_at: str) -> Record:
    """Read one model page of the Hugging Face API, asked for with ``?blobs=true``."""
    page = _load(metadata)
    try:
        commit, card = page["sha"], page.get("cardData") or {}
        if not _COMMIT.match(commit):
            raise ContractError("moving_reference")
        files = [_model_file(item) for item in page["siblings"]]
        numbers = page.get("safetensors") or {}
        base = card.get("base_model") or []
        payload = {
            "source": {"host": "huggingface.co", "repository": page["id"], "revision": commit},
            "license": card.get("license"), "gated": page["gated"] is not False,
            "parameters": numbers.get("total"),
            "stored_as": sorted(numbers.get("parameters") or {}),
            "base_models": sorted([base] if isinstance(base, str) else base),
            # A model that names its own code would run it while loading.
            "needs_own_code": bool((page.get("config") or {}).get("auto_map")),
            "depends_on": [], "files": sorted(files, key=lambda item: str(item["path"])),
        }
    except (AttributeError, KeyError, TypeError):
        raise ContractError("unreadable_metadata") from None
    return _record(payload, metadata, observed_at)


def package_candidate(metadata: bytes, *, observed_at: str) -> Record:
    """Read one release page of the Python Package Index JSON API."""
    page = _load(metadata)
    try:
        about = page["info"]
        files = [{
            "path": item["filename"], "size": item["size"], "sha256": f"sha256:{item['digests']['sha256']}",
            "git_blob": None, "role": "runtime", "format": None,
        } for item in page["urls"] if not item["yanked"]]
        payload = {
            "source": {"host": "pypi.org", "repository": about["name"], "revision": about["version"]},
            "license": about.get("license_expression"), "gated": False, "parameters": None, "stored_as": [],
            "base_models": [], "needs_own_code": True,
            # Extras are optional, so they are left out.
            "depends_on": sorted(item for item in about["requires_dist"] or [] if "extra ==" not in item),
            "files": sorted(files, key=lambda item: str(item["path"])),
        }
    except (AttributeError, KeyError, TypeError):
        raise ContractError("unreadable_metadata") from None
    return _record(payload, metadata, observed_at)


def gaps(record: Record) -> list[str]:
    """What still stands between this candidate and a manifest that ``Verifier.manifest`` accepts."""
    body = _checked(record)
    files = body["files"]
    found = {"acquisition_not_approved", "attestation_missing", "license_not_reviewed", "rights_not_decided"}
    if body["license"] is None:
        found.add("license_not_stated")
    if any(item["sha256"] is None for item in files if item["role"]):
        found.add("digest_unknown")
    if any(item["role"] is None for item in files):
        found.add("files_left_out")
    if body["gated"]:
        found.add("access_restricted")
    if body["base_models"]:
        found.add("base_manifest_missing")
    if body["needs_own_code"]:
        found.add("runs_own_code")
    if body["source"]["host"] == "pypi.org":
        # Version ranges choose other packages on another day.
        return sorted(found | ({"dependencies_not_locked"} if body["depends_on"] else set()) | ({"no_files"} if not files else set()))
    roles = {item["role"] for item in files}
    found |= {f"{role}_missing" for role in {*REQUIRED, "weights"} - roles}
    if body["parameters"] is None:
        found.add("size_unknown")
    return sorted(found | {"training_data_unknown"})


def check_bytes(record: Record, path: str, data: bytes) -> str:
    """The SHA-256 of ``data``, once it is shown to be the file that this candidate lists.

    For files the publisher lists only by Git id, that id uses SHA-1. It finds a mistake or a new version, not
    a file made to collide.
    """
    body = _checked(record)
    listed = [item for item in body["files"] if item["path"] == path]
    if not listed:
        raise ContractError("not_listed")
    item, digest = listed[0], sha256(data)
    header = b"blob %d\0" % len(data)
    blob = hashlib.sha1(header + data, usedforsecurity=False).hexdigest()
    if len(data) != item["size"] or (digest != item["sha256"] if item["sha256"] else blob != item["git_blob"]):
        raise ContractError("not_the_candidate")
    return digest


def same_files(record: Record, manifest: Mapping[str, Any]) -> None:
    """Refuse a manifest that is not exactly this candidate, unconverted.

    A quantized or converted build is another model. It needs the manifest of its source as its base.
    """
    body = _checked(record)
    listed = {part_name(item["path"]): item for item in body["files"] if item["role"]}
    parts = {item["name"]: item for item in manifest["components"] if item["role"] in _published(body)}
    if manifest["quantization"] is not None or manifest["adapters"]:
        raise ContractError("converted_build")
    if set(parts) != set(listed):
        raise ContractError("not_the_candidate")
    for path, item in listed.items():
        part = parts[path]
        if (part["role"], part["format"], part["size"]) != (item["role"], item["format"], item["size"]) or (
            item["sha256"] is not None and part["artifact_digest"] != item["sha256"]
        ):
            raise ContractError("not_the_candidate")


def part_name(path: str) -> str:
    """The name of a file in a manifest, which has no folders."""
    return path.replace("/", "--")


def _published(body: Mapping[str, Any]) -> set[str]:
    """Roles that the publisher's files fill. The rest, such as the runtime, comes from elsewhere."""
    named = {item["role"] for item in body["files"] if item["role"]}
    return named | {role for role, _ in _FIXED.values()} | {"module_config", "weights"}


def _checked(record: Record) -> dict[str, Any]:
    verify(record)
    if record["envelope"]["kind"] != KIND:
        raise ContractError("wrong_record_kind")
    body: dict[str, Any] = record["payload"]
    return body


def _model_file(item: Mapping[str, Any]) -> dict[str, Any]:
    path, large = item["rfilename"], item.get("lfs")
    role, format = _role(path)
    return {
        "path": path, "size": item["size"], "sha256": f"sha256:{large['sha256']}" if large else None,
        "git_blob": None if large else item["blobId"], "role": role, "format": format,
    }


def _role(path: str) -> tuple[str | None, str | None]:
    """The part a file plays in a manifest, or nothing if it must be left out."""
    if path in _FIXED:
        return _FIXED[path]
    if _LICENSE.match(path):
        return "license", "text"
    if _MODULES.match(path):
        return "module_config", "json"
    if PurePosixPath(path).name != path:
        return None, None
    if path.endswith(".safetensors"):
        check_name(path)
        return "weights", "safetensors"
    return None, None


def _load(metadata: bytes) -> dict[str, Any]:
    try:
        page = json.loads(metadata)
    except (ValueError, RecursionError):
        raise ContractError("unreadable_metadata") from None
    if not isinstance(page, dict):
        raise ContractError("unreadable_metadata")
    return page


def _record(payload: dict[str, Any], metadata: bytes, observed_at: str) -> Record:
    source = payload["source"]
    return seal(
        kind=KIND, subject_id=f"candidate:{source['host']}/{source['repository']}@{source['revision']}",
        payload={"schema_version": "1.0.0", "status": "CANDIDATE", "metadata_digest": sha256(metadata), **payload},
        purpose="evidence", actor={"id": "producer:candidate", "role": "producer"}, policy_epoch=0,
        created_at=observed_at, outcome="NO_DECISION", reasons=["publisher_claims_only"],
        invalidated_by=["revision_changed", "license_changed"],
    )
