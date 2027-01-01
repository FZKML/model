"""One OS artifact connected to everything it stands on, and when that stops being true (#41)."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fzkml_common import Record, sha256
from gen.machine import tampered
from gen.release_link import NEW, OLD, OS_COMMIT, build_graph, complete, core, os_node, parts, released
from support import NOW, ContractTest, digest, note
from traceability import edge, impact, outdated, trace
from traceability.pin import pinned
from traceability.revision import KERNEL, VECTORS, snapshot


class Trace(ContractTest):
    def of(self, nodes: Any, edges: Any, name: str = "os:image") -> Any:
        return trace(build_graph(nodes, edges), name, created_at=NOW)

    def test_a_complete_trace(self) -> None:
        payload = self.of(*complete())["payload"]
        self.assertEqual((payload["os_revision"], payload["core_revisions"]), (OS_COMMIT, [OLD]))
        self.assertEqual((payload["standing"], payload["release"], payload["missing"]), ("DEVELOPMENT", None, []))
        self.assertEqual([item["id"] for item in payload["inputs"]], [
            "core:crate", "core:fixture", "core:spec", "core:toolchain", "os:config", "os:image", "os:lock",
            "os:scope", "os:target", "os:toolchain"])

    def test_what_is_not_named_is_missing(self) -> None:
        nodes, edges = complete()
        for name, kind in (("os:lock", "feature_lock"), ("os:target", "build_target"), ("os:config", "configuration"),
                           ("os:scope", "verification_scope"), ("core:fixture", "fixture")):
            found = self.of(nodes, [item for item in edges if item["target"] != name])
            self.assertEqual(found["payload"]["missing"], [kind])
            self.assertIn("inputs_missing", found["envelope"]["decision"]["reasons"])
        # An artifact is not its own input.
        self.assertIn("toolchain", self.of(nodes, [], "os:toolchain")["payload"]["missing"])
        alone = self.of(nodes, [])["payload"]
        self.assertEqual(alone["missing"], ["build_target", "configuration", "core_revision", "feature_lock", "fixture",
                                            "spec", "toolchain", "verification_scope"])

    def test_only_a_bound_release_is_a_release(self) -> None:
        nodes, edges = complete()
        for status, standing in (("MERGED", "DEVELOPMENT"), ("CANDIDATE", "DEVELOPMENT"), ("UNKNOWN", "UNKNOWN")):
            nodes["os:image"]["status"] = status
            found = self.of(nodes, edges)
            self.assertEqual(found["payload"]["standing"], standing)
            self.assertIn("not_a_release", found["envelope"]["decision"]["reasons"])
        nodes["os:image"]["status"] = "RELEASED"  # with no release behind it
        self.refused("release_unbound", self.of, nodes, edges)

    def test_a_release_names_its_unreleased_inputs(self) -> None:
        found = self.of(*released())
        self.assertEqual((found["payload"]["standing"], found["payload"]["release"]), ("RELEASED", "os:v1"))
        self.assertNotIn("not_a_release", found["envelope"]["decision"]["reasons"])
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertIn("core:spec", found["payload"]["unreleased_inputs"])
        self.assertNotIn("os:image", found["payload"]["unreleased_inputs"])

    def test_two_core_revisions_are_both_shown(self) -> None:
        nodes, edges = complete()
        nodes["core:fixture"] = core("core:fixture", "fixture", "2", NEW)
        self.assertEqual(self.of(nodes, edges)["payload"]["core_revisions"], [OLD, NEW])

    def test_only_os_artifacts(self) -> None:
        self.refused("wrong_side", self.of, *complete(), "core:crate")
        self.refused("unknown_node", self.of, *complete(), "os:absent")
        self.refused("unknown_kind", trace, note(), "os:image", created_at=NOW)

    def test_graph_versions(self) -> None:
        old, new = build_graph(*parts()), build_graph(*complete())
        self.assertEqual((old["payload"]["schema_version"], new["payload"]["schema_version"]), ("1.0.0", "1.1.0"))
        for pair, version in (((old, old), "1.0.0"), ((old, new), "1.1.0"), ((new, old), "1.1.0")):
            self.assertEqual(impact(*pair, created_at=NOW)["payload"]["schema_version"], version)


class Outdated(ContractTest):
    def setUp(self) -> None:
        self.nodes, self.edges = complete()
        self.found = trace(build_graph(self.nodes, self.edges), "os:image", created_at=NOW)

    def now(self) -> list[str]:
        return outdated(self.found, build_graph(self.nodes, self.edges))

    def test_each_kind_of_input(self) -> None:
        for name, reason in {
            "core:spec": "specification_changed", "core:fixture": "fixture_changed", "core:crate": "dependency_changed",
            "os:lock": "dependency_changed", "core:toolchain": "toolchain_changed", "os:toolchain": "toolchain_changed",
            "os:config": "configuration_changed", "os:target": "build_target_changed",
            "os:scope": "verification_scope_changed", "os:image": "artifact_changed",
        }.items():
            kept = self.nodes[name]
            self.nodes[name] = {**kept, "digest": digest("0")}
            self.assertEqual(self.now(), [reason], name)
            # The same change also voids the reviews and claims of the graph.
            old = build_graph(*complete())
            self.assertIn("os:review", impact(old, build_graph(self.nodes, self.edges), created_at=NOW)["payload"]["invalidated"])
            self.nodes[name] = kept
        self.assertEqual(self.now(), [])

    def test_unrelated_changes_leave_it_current(self) -> None:
        self.nodes["os:docs-claim"] = os_node("os:docs-claim", "claim", "0")
        self.edges.append(edge("os:docs-claim", "core:spec"))
        self.assertEqual(self.now(), [])

    def test_same_bytes_at_another_commit(self) -> None:
        self.nodes["core:spec"] = core("core:spec", "spec", "1", NEW)
        self.assertEqual(self.now(), ["revision_changed"])

    def test_status_features_and_links(self) -> None:
        self.nodes["core:spec"]["status"] = "CANDIDATE"
        self.assertEqual(self.now(), ["release_changed"])
        self.nodes["core:spec"]["status"] = "MERGED"
        self.nodes["core:crate"]["features"] = ["std", "verify"]
        kept = self.edges
        self.edges = [{**item, "features": ["std", "verify"]} if item["target"] == "core:crate" else item for item in kept]
        self.assertEqual(self.now(), ["dependency_changed"])
        self.nodes["core:crate"]["features"] = ["verify"]
        self.edges = [*kept, edge("os:image", "core:spec")]  # Nothing new, connected in another way.
        self.assertEqual(self.now(), ["dependency_changed"])

    def test_release_evidence_changes_without_an_explicit_edge(self) -> None:
        nodes, edges = released()
        before = build_graph(nodes, edges)
        found = trace(before, "os:image", created_at=NOW)
        self.assertIn("os:v1", {item["id"] for item in found["payload"]["inputs"]})
        nodes["os:v1"] = os_node("os:v1", "release", "a", status="RELEASED")
        after = build_graph(nodes, edges)
        self.assertEqual(outdated(found, after), ["release_changed"])
        invalidated = impact(before, after, created_at=NOW)["payload"]["invalidated"]
        self.assertIn("os:image", invalidated)
        self.refused("dependency_cycle", build_graph, nodes, [*edges, edge("os:v1", "os:image")])

    def test_unidentified_repository_cannot_claim_a_release(self) -> None:
        nodes, edges = released()
        for row in nodes.values():
            if row["side"] == "os":
                row["repository_id"] = None
        self.refused("release_unbound", build_graph, nodes, edges)

    def test_removed_artifact_still_checks_the_replacement_graph(self) -> None:
        self.refused("unknown_kind", outdated, self.found, note())
        nodes, edges = parts()
        del nodes["os:image"]
        edges = [item for item in edges if "os:image" not in (item["source"], item["target"])]
        after = build_graph(nodes, edges)
        self.assertEqual(outdated(self.found, after), ["artifact_removed"])
        bad = tampered(after, edges=[edge("core:spec", "os:toolchain")])
        self.refused("reverse_dependency", outdated, self.found, bad)

    def test_added_and_removed(self) -> None:
        self.nodes["os:config-2"] = os_node("os:config-2", "configuration", "0")
        self.edges.append(edge("os:image", "os:config-2"))
        self.assertEqual(self.now(), ["configuration_changed"])
        self.nodes, self.edges = complete()
        self.edges = [item for item in self.edges if item["target"] != "core:fixture"]
        self.assertEqual(self.now(), ["fixture_changed"])
        del self.nodes["os:image"]
        self.edges = [item for item in self.edges if "os:image" not in (item["source"], item["target"])]
        self.assertEqual(self.now(), ["artifact_removed"])
        self.refused("unknown_kind", outdated, note(), build_graph(self.nodes, self.edges))


def commit(where: Path, files: dict[str, str]) -> str:
    git = ["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    where.mkdir(exist_ok=True)
    subprocess.run([*git, "init", "-q"], check=True)
    for name, text in files.items():
        Path(where, name).parent.mkdir(parents=True, exist_ok=True)
        Path(where, name).write_text(text, encoding="utf-8")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "synthetic"], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


CORE = {"Cargo.lock": "core lock", "rust-toolchain.toml": "[toolchain]\n", "specs/a.json": "1", "specs/vectors/v.json": "1"}
SYSTEM = {
    ".cargo/config.toml": "", "Cargo.toml": "", "Cargo.lock": "os lock",
    "rust-toolchain.toml": '[toolchain]\ntargets = ["x86_64-unknown-none"]\n',
    "kernel/Cargo.toml": '[dependencies]\nlib = { path = "../crates/lib" }\nserde = "1"\n', "kernel/build.rs": "",
    "kernel/linker.ld": "", "kernel/src/main.rs": "1", "crates/lib/src/lib.rs": "1", "crates/unused/src/lib.rs": "1",
    "crates/lib/Cargo.toml": '[target."cfg(unix)".dependencies]\ndeep = { path = "../deep" }\n',
    "crates/made/Cargo.toml": "", "crates/made/build.rs": "1",
    "crates/deep/Cargo.toml": '[build-dependencies]\nlib = { path = "../lib/./" }\nmade = { path = "../made" }\n', "crates/deep/src/lib.rs": "1",
    "docs/hardware/test-matrix.json": "{}", "tools/qemu/pins.json": "{}",
    **{f"tools/ci/{name}.sh": "" for name in ("os-kernel", "os-qemu", "os-fixtures", "baseline-negative", "fixtures-negative")},
    "tools/fixtures/compare_baseline.py": "", "tools/fixtures/hosted-baseline.sh": "", "tools/fixtures/pilot_a1.py": "",
    "fixtures/pilot-a1/SHA256SUMS": (f"{sha256(b'1')[7:]}  upstream/specs/a.json\n"
                                    f"{sha256(b'1')[7:]}  upstream/specs/vectors/v.json\n"),
    "fixtures/pilot-a1/upstream/specs/a.json": "1",
    "fixtures/pilot-a1/upstream/specs/vectors/v.json": "1",
}


class RealObjects(ContractTest):
    """The Git reader, on two throwaway repositories."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.core, self.system = Path(folder.name, "core"), Path(folder.name, "os")
        self.pin = commit(self.core, CORE)
        self.first = commit(self.system, {**SYSTEM, "fixtures/pilot-a1/PIN": f"commit={self.pin}\n"})

    def at(self, os_commit: str, **changes: Any) -> Any:
        return snapshot(self.core, self.system, os_commit=os_commit, **{"core_main": self.pin, "os_main": os_commit, **changes})

    def reasons(self, name: str, files: dict[str, str]) -> set[str]:
        found = trace(self.at(self.first), name, created_at=NOW)
        self.assertEqual(outdated(found, self.at(self.first)), [])
        return set(outdated(found, self.at(commit(self.system, files)))) - {"revision_changed"}

    def test_both_artifacts(self) -> None:
        kernel, vectors = (trace(self.at(self.first), name, created_at=NOW)["payload"] for name in (KERNEL, VECTORS))
        self.assertEqual((kernel["core_revisions"], kernel["missing"]), ([], ["core_revision", "fixture", "spec"]))
        self.assertEqual((vectors["core_revisions"], vectors["missing"]), ([self.pin], ["build_target"]))
        self.assertEqual({kernel["standing"], vectors["standing"]}, {"DEVELOPMENT"})
        kinds = {item["id"]: item["kind"] for item in vectors["inputs"]}
        self.assertEqual((kinds["core:specs/a.json"], kinds["core:specs/vectors/v.json"]), ("spec", "fixture"))

    def test_local_replacement_cannot_change_exact_commit_evidence(self) -> None:
        candidate = commit(self.core, {"specs/a.json": "2"})

        def replay() -> tuple[Record, Record, list[str]]:
            return pinned(self.core, self.system, self.first, "fixtures/pilot-a1", candidate, created_at=NOW)

        expected, expected_imports = self.at(self.first), replay()
        replacement = commit(self.system, {"kernel/src/main.rs": "different", "fixtures/pilot-a1/PIN": "commit=main\n"})
        subprocess.run(["git", "-C", str(self.system), "replace", self.first, replacement], check=True)
        subprocess.run(["git", "-C", str(self.core), "replace", self.pin, candidate], check=True)
        self.assertEqual(self.at(self.first), expected)
        self.assertEqual(replay(), expected_imports)

    def test_kernel_changes(self) -> None:
        for path, reasons in {
            "kernel/src/main.rs": {"artifact_changed"}, "crates/lib/src/lib.rs": {"artifact_changed"},
            "crates/deep/src/lib.rs": {"artifact_changed"}, "crates/unused/src/lib.rs": set(),
            "crates/made/build.rs": {"artifact_changed"},
            "Cargo.lock": {"dependency_changed"}, ".cargo/config.toml": {"configuration_changed"},
            "kernel/linker.ld": {"artifact_changed", "configuration_changed"},
            "tools/qemu/pins.json": {"verification_scope_changed"},
        }.items():
            with self.subTest(path):
                self.setUp()
                self.assertEqual(self.reasons(KERNEL, {path: "changed"}), reasons)

    def test_vector_changes(self) -> None:
        self.assertEqual(self.reasons(VECTORS, {"tools/fixtures/pilot_a1.py": "changed", "Cargo.lock": "changed"}),
                         {"verification_scope_changed"})
        self.setUp()
        moved = commit(self.core, {"specs/a.json": "2", "rust-toolchain.toml": "[toolchain]\nchannel = 'x'\n"})
        found = trace(self.at(self.first), VECTORS, created_at=NOW)
        after = commit(self.system, {"fixtures/pilot-a1/PIN": f"commit={moved}\n", "fixtures/pilot-a1/upstream/specs/a.json": "2",
                                     "fixtures/pilot-a1/SHA256SUMS": SYSTEM["fixtures/pilot-a1/SHA256SUMS"].replace(
                                         f"{sha256(b'1')[7:]}  upstream/specs/a.json", f"{sha256(b'2')[7:]}  upstream/specs/a.json")})
        self.assertEqual(set(outdated(found, self.at(after, core_main=moved))), {
            "artifact_changed", "configuration_changed", "revision_changed", "specification_changed", "toolchain_changed"})
        # The pin is not on the main branch that is known here.
        payload = trace(self.at(after), VECTORS, created_at=NOW)["payload"]
        self.assertEqual({item["status"] for item in payload["inputs"] if item["side"] == "core"}, {"UNKNOWN"})

    def test_code_that_is_not_on_main(self) -> None:
        later = commit(self.system, {"Cargo.lock": "2"})
        self.assertEqual(trace(self.at(later, os_main=self.first), KERNEL, created_at=NOW)["payload"]["standing"], "UNKNOWN")
        self.refused("moving_reference", self.at, "main")
        self.refused("moving_reference", self.at, self.first, core_main="main")
        self.refused("source_unavailable", self.at, "0" * 40)
        self.refused("source_unavailable", self.at, self.first, core_main="0" * 40)

    def test_bad_sources(self) -> None:
        for files, code in (
            ({"rust-toolchain.toml": "[toolchain]\n"}, "unknown_target"), ({"kernel/Cargo.toml": "["}, "malformed_source"),
            ({"kernel/Cargo.toml": '[dependencies]\nx = { path = "../../../x" }\n'}, "unsupported_dependency"),
            ({"kernel/Cargo.toml": "[dependencies]\nx = { workspace = true }\n"}, "unsupported_dependency"),
            ({"kernel/Cargo.toml": '[dependencies]\nx = { path = "../absent" }\n'}, "source_unavailable"),
            ({"fixtures/pilot-a1/upstream/specs/a.json": "2"}, "imported_bytes_differ"),
            ({"fixtures/pilot-a1/SHA256SUMS": ""}, "import_inventory_mismatch"),
            ({"fixtures/pilot-a1/PIN": f"repository=https://example.invalid/fixture\ncommit={self.pin}\n"},
             "pin_repository_mismatch"),
            ({"fixtures/pilot-a1/PIN": "commit=main\n"}, "moving_reference"),
            ({"fixtures/pilot-a1/PIN": f"commit={self.pin}\ncommit={self.pin}\n"}, "moving_reference"),
        ):
            with self.subTest(code):
                self.setUp()
                self.refused(code, self.at, commit(self.system, files))


if __name__ == "__main__":
    unittest.main()
