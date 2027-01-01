"""Source facts stay separate from actual native or hardware observations."""

from fzkml_common import canonical, load, sha256
from os_assurance.conformance.inventory import KERNEL_MANIFEST, TOOLCHAIN, runtime_inventory
from support import NOW, ContractTest

COMMIT = "a" * 40


class RuntimeInventory(ContractTest):
    def test_exact_source_bounds_and_toolchain_declarations(self) -> None:
        files = {
            TOOLCHAIN: b'[toolchain]\nchannel="1.100.1"\ntargets=["x86_64-unknown-none"]\n',
            KERNEL_MANIFEST: b'[features]\nqemu-test=[]\n',
            "kernel/src/main.rs": b"#![no_std]\n",
            "tools/porting/verifier-probe/Cargo.toml": b"[package]\nname='probe'\n",
            "docs/porting/verifier-matrix.md": b"# Invented marker in a source document",
        }
        result = runtime_inventory(COMMIT, files.get, created_at=NOW)
        self.assertEqual(load(canonical(result)), result)
        value = result["payload"]
        self.assertEqual(value["source_commit"], COMMIT)
        self.assertEqual(value["toolchain_channel"], "1.100.1")
        self.assertEqual(value["declared_targets"], ["x86_64-unknown-none"])
        self.assertEqual(value["declared_kernel_features"], ["qemu-test"])
        states = {row["capability"]: row["state"] for row in value["capabilities"]}
        self.assertEqual([states[key] for key in ("kernel", "verifier_reference", "native_verifier", "native_inference")],
                         ["SOURCE_PRESENT", "REFERENCE_ONLY", "UNRESOLVED", "UNRESOLVED"])
        digests = {row["path"]: row["digest"] for row in value["files"]}
        self.assertEqual(digests[TOOLCHAIN], sha256(files[TOOLCHAIN]))
        self.assertIsNone(digests["services/model-runtime/Cargo.toml"])
        self.assertNotIn(b"Invented marker", canonical(result))
        self.assertEqual(value["independent_acceptance"], "NOT_OBTAINED")
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        files["kernel/src/main.rs"] += b"\n"
        self.assertNotEqual(runtime_inventory(COMMIT, files.get, created_at=NOW)["envelope"]["digest"],
                            result["envelope"]["digest"])

    def test_missing_and_malformed_source_inputs(self) -> None:
        empty = runtime_inventory(COMMIT, {}.get, created_at=NOW)["payload"]
        self.assertEqual({row["state"] for row in empty["capabilities"]}, {"UNRESOLVED"})
        self.assertIsNone(empty["toolchain_channel"])
        for path, data in ((TOOLCHAIN, b"[bad"), (TOOLCHAIN, b"toolchain=1"),
                           (TOOLCHAIN, b"[toolchain]\ntargets='unknown'"),
                           (KERNEL_MANIFEST, b"[features]\nfast=true")):
            self.refused("unreadable_manifest", runtime_inventory, COMMIT, {path: data}.get, created_at=NOW)
        self.refused("invalid_inventory_source", runtime_inventory, COMMIT,
                     {TOOLCHAIN: b" " * ((1 << 20) + 1)}.get, created_at=NOW)
        self.refused("schema_violation", runtime_inventory, "main", {}.get, created_at=NOW)
