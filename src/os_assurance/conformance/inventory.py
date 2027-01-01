"""Record native-runtime source inputs without running code from the inspected tree."""

import tomllib
from collections.abc import Callable
from typing import Any

from fzkml_common import ContractError, Record, seal, sha256

TOOLCHAIN = "rust-toolchain.toml"
KERNEL_MANIFEST = "kernel/Cargo.toml"
CAPABILITIES = {
    "kernel": ("kernel/src/main.rs", KERNEL_MANIFEST),
    "virtual_memory": ("kernel/src/vm.rs", "crates/fzkml-paging/Cargo.toml"),
    "process_scheduling": ("kernel/src/process.rs", "kernel/src/sched.rs"),
    "capability_ipc": ("kernel/src/caps.rs", "kernel/src/ipc.rs"),
    "device_authority": ("kernel/src/devmap.rs", "kernel/src/irq.rs"),
    "fault_supervision": ("kernel/src/exceptions.rs", "crates/fzkml-supervise/Cargo.toml"),
    "user_runtime": ("crates/fzkml-runtime/Cargo.toml", "services/init/Cargo.toml"),
    "verifier_reference": ("tools/porting/verifier-probe/Cargo.toml", "docs/porting/verifier-matrix.md"),
    "native_verifier": ("services/verifyd/Cargo.toml",),
    "native_inference": ("services/model-runtime/Cargo.toml",),
}
_MAX_SOURCE_BYTES = 1 << 20


def _source(read: Callable[[str], bytes | None], path: str) -> bytes | None:
    try:
        data = read(path)
    except OSError:
        raise ContractError("source_unavailable") from None
    if data is not None and (not isinstance(data, bytes) or len(data) > _MAX_SOURCE_BYTES):
        raise ContractError("invalid_inventory_source")
    return data


def _section(data: bytes | None, key: str) -> dict[str, Any]:
    if data is None:
        return {}
    try:
        value = tomllib.loads(data.decode("utf-8")).get(key, {})
    except (UnicodeError, tomllib.TOMLDecodeError):
        raise ContractError("unreadable_manifest") from None
    if not isinstance(value, dict):
        raise ContractError("unreadable_manifest")
    return value


def runtime_inventory(
    os_commit: str, read: Callable[[str], bytes | None], *, created_at: str,
) -> Record:
    """List pinned source paths and declarations from a caller-selected Git tree.

    ``read`` must supply bytes of that commit, with None for a missing path. A path and
    digest describe a source input. Neither the Rust tools nor the guest execute here.
    """
    paths = {TOOLCHAIN, *(path for group in CAPABILITIES.values() for path in group)}
    files = {path: _source(read, path) for path in sorted(paths)}
    digests = {path: sha256(value) if value is not None else None for path, value in files.items()}
    declarations = _section(files[TOOLCHAIN], "toolchain")
    features = _section(files[KERNEL_MANIFEST], "features")
    targets = declarations.get("targets", [])
    channel = declarations.get("channel")
    if (not isinstance(targets, list) or not all(isinstance(item, str) for item in targets)
            or channel is not None and not isinstance(channel, str)
            or any(not isinstance(value, list) or not all(isinstance(item, str) for item in value)
                   for value in features.values())):
        raise ContractError("unreadable_manifest")

    capabilities = []
    for name, sources in CAPABILITIES.items():
        state = "REFERENCE_ONLY" if name == "verifier_reference" else "SOURCE_PRESENT"
        capabilities.append({"capability": name, "state": state if all(files[path] for path in sources) else "UNRESOLVED",
                             "sources": list(sources)})
    return seal(
        kind="native.runtime_inventory", subject_id=f"git:fzkml-os:{os_commit}:native-runtime",
        purpose="evidence", actor={"id": "tool:os-runtime-inventory", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION", reasons=["source_inventory_only", "runtime_not_observed"],
        invalidated_by=["source_commit_changed", "toolchain_changed", "feature_set_changed", "target_changed"],
        payload={"schema_version": "1.0.0", "source_commit": os_commit,
                 "toolchain_channel": channel, "declared_targets": sorted(set(targets)),
                 "declared_kernel_features": sorted(features),
                 "files": [{"path": path, "digest": digest} for path, digest in digests.items()],
                 "capabilities": capabilities, "independent_acceptance": "NOT_OBTAINED"},
    )
