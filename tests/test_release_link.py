"""OS depends on exact Core bytes, never the reverse, and a change voids what used them (#41)."""

import random
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fzkml_common import sha256
from gen.machine import tampered
from gen.release_link import NEW, OLD, OS_COMMIT, build_graph, core, os_node, parts, upgraded
from support import NOW, ContractTest, digest, note
from traceability import CORE_ID, consumed, edge, impact, node, verify_graph
from traceability.pin import pinned


class Graph(ContractTest):
    def changed(self, code: str, nodes: dict[str, Any] | None = None, edges: list[Any] | None = None) -> None:
        old, links = parts()
        self.refused(code, build_graph, {**old, **(nodes or {})}, links + (edges or []))

    def test_core_never_depends_on_os(self) -> None:
        self.changed("reverse_dependency", edges=[edge("core:spec", "os:toolchain")])
        # Not by relabelling a repository either.
        fake = {**core("core:spec", "spec", "1"), "side": "os"}
        self.changed("wrong_side", {"core:spec": fake})
        self.changed("wrong_side", {"x": {**os_node("x", "crate", "1"), "side": "core"}})

    def test_only_full_commits(self) -> None:
        for revision in (None, "main", "v1.0.0", "1234567", "A" * 40, OLD + "\n"):
            self.refused("moving_reference", node, "x", "crate", "core", repository_id=CORE_ID,
                         revision=revision, digest=digest("1"))

    def test_shape(self) -> None:
        self.changed("dependency_cycle", edges=[edge("os:toolchain", "os:image")])
        self.changed("dependency_cycle", edges=[edge("os:image", "os:image")])
        self.changed("duplicate_edge", edges=[edge("os:image", "core:fixture")])
        self.changed("unknown_node", edges=[edge("os:image", "core:absent")])
        nodes, edges = parts()
        self.refused("duplicate_node", build_graph, {**nodes, "again": nodes["core:spec"]}, edges)

    def test_feature_drift(self) -> None:
        for features in (["verify", "std"], [], None):
            crate = core("core:crate", "crate", "3", features=features)
            self.changed("feature_drift", {"core:crate": crate})

    def test_release_claims(self) -> None:
        release = core("core:v1", "release", "d", status="RELEASED")
        released = {"status": "RELEASED", "release": "core:v1"}
        nodes, edges = parts()
        good = {**nodes, "core:v1": release, "core:spec": core("core:spec", "spec", "1", **released)}
        self.assertNotIn("no_release_known", build_graph(good, edges)["envelope"]["decision"]["reasons"])
        spec = core("core:spec", "spec", "1", **released)
        for wrong in (None, core("core:v1", "release", "d", NEW, status="RELEASED"),
                      core("core:v1", "release", "d", status="CANDIDATE"),
                      core("core:v1", "crate", "d", status="MERGED"),
                      os_node("core:v1", "release", "d", status="RELEASED")):
            self.changed("release_unbound", {"core:spec": spec, **({"core:v1": wrong} if wrong else {})})
        for status in ("CANDIDATE", "MERGED", "UNKNOWN"):
            unmerged = core("core:spec", "spec", "1", status=status, release="core:v1")
            self.changed("unmerged_as_released", {"core:v1": release, "core:spec": unmerged})
        image = {
            "os:v1": os_node("os:v1", "release", "e", status="RELEASED"),
            "os:image": os_node("os:image", "image", "5", status="RELEASED", release="os:v1"),
        }
        self.changed("unreleased_dependency", {**image, "core:fixture": core(
            "core:fixture", "fixture", "2", status="CANDIDATE")})

    def test_a_release_cannot_rest_on_a_candidate_further_down(self) -> None:
        nodes, edges = parts()
        nodes["os:v1"] = os_node("os:v1", "release", "e", status="RELEASED")
        for item in nodes.values():
            if item["side"] == "os" and item["kind"] in ("image", "toolchain"):
                item.update(status="RELEASED", release="os:v1")
        build_graph(nodes, edges)
        for status in ("CANDIDATE", "UNKNOWN"):
            nodes["core:spec"] = core("core:spec", "spec", "1", status=status)
            self.refused("unreleased_dependency", build_graph, nodes, edges)
        self.refused("unknown_kind", consumed, note(), "os:image")
        self.refused("schema_violation", build_graph, {"x": {}}, [])

    def test_unknown_repository_id_is_said_and_never_core(self) -> None:
        nodes, _ = parts()
        for item in nodes.values():
            item["repository_id"] = CORE_ID if item["side"] == "core" else None
        record = build_graph(nodes, [])
        self.assertIn("repository_id_unknown", record["envelope"]["decision"]["reasons"])
        nodes["core:spec"]["repository_id"] = None
        self.refused("wrong_side", build_graph, nodes, [])

    def test_consumed(self) -> None:
        record = build_graph(*parts())
        self.assertEqual([item["id"] for item in consumed(record, "os:image")],
                         ["core:crate", "core:fixture", "core:spec", "core:toolchain"])
        self.assertEqual({item["revision"] for item in consumed(record, "os:image")}, {OLD})
        self.assertEqual(consumed(record, "os:docs-claim"), [])
        self.refused("unknown_node", consumed, record, "os:absent")
        bad = tampered(record, edges=[edge("core:spec", "os:image")])
        self.refused("reverse_dependency", consumed, bad, "os:image")


class Impact(ContractTest):
    def test_fixture_change_voids_only_what_used_it(self) -> None:
        before, after = upgraded()
        found = impact(before, after, created_at=NOW)["payload"]
        self.assertEqual(found["changed"], [{"id": "core:fixture", "change": "modified"}])
        self.assertEqual(found["invalidated"], ["core:fixture", "os:attestation", "os:image",
                                                "os:parity-claim", "os:review", "os:sbom"])
        self.assertEqual(found["historical"], ["os:attestation", "os:parity-claim", "os:review"])
        self.assertTrue(all(row["because"] == ["core:fixture"] for row in found["requalify"]))
        self.refused("unknown_kind", impact, before, note(), created_at=NOW)

    def test_same_bytes_at_another_revision_still_requalify(self) -> None:
        nodes, edges = parts()
        before = build_graph(nodes, edges)
        nodes["core:spec"] = core("core:spec", "spec", "1", NEW)
        found = impact(before, build_graph(nodes, edges), created_at=NOW)["payload"]
        self.assertIn("os:review", found["invalidated"])

    def test_dropped_dependency_and_removed_node(self) -> None:
        nodes, edges = parts()
        before = build_graph(nodes, edges)
        kept = [item for item in edges if item["target"] != "core:fixture"]
        found = impact(before, build_graph(nodes, kept), created_at=NOW)["payload"]
        self.assertEqual(found["changed"], [{"id": "os:image", "change": "modified"}])
        self.assertIn("os:review", found["invalidated"])
        del nodes["core:fixture"]
        kept = [item for item in kept if item["source"] != "core:fixture"]
        found = impact(before, build_graph(nodes, kept), created_at=NOW)["payload"]
        self.assertIn({"id": "core:fixture", "change": "removed"}, found["changed"])
        self.assertNotIn("core:fixture", [row["id"] for row in found["requalify"]])

    def test_no_change(self) -> None:
        before = build_graph(*parts())
        found = impact(before, before, created_at=NOW)
        self.assertEqual(found["envelope"]["decision"]["reasons"], ["nothing_changed"])
        self.assertEqual((found["payload"]["invalidated"], found["payload"]["requalify"]), ([], []))

    def test_a_change_reaches_exactly_its_consumers(self) -> None:
        """Compare with a plain reachability check on random graphs."""
        pick = random.Random(41)
        for _ in range(40):
            size = pick.randrange(2, 12)
            links = {(a, b) for a in range(size) for b in range(a) if pick.random() < 0.3}
            nodes = {f"os:n{n}": os_node(f"os:n{n}", "crate", "1") for n in range(size)}
            edges = [edge(f"os:n{a}", f"os:n{b}") for a, b in links]
            before = build_graph(nodes, edges)
            hit = pick.randrange(size)
            nodes[f"os:n{hit}"] = os_node(f"os:n{hit}", "crate", "2")
            reached = {hit}
            for a in range(hit, size):
                if any((a, b) in links for b in reached):
                    reached.add(a)
            found = impact(before, build_graph(nodes, edges), created_at=NOW)["payload"]["invalidated"]
            self.assertEqual(set(found), {f"os:n{n}" for n in reached})
        self.assertEqual(len(OS_COMMIT), 40)


class Pin(ContractTest):
    """The replay tool, on two throwaway repositories."""

    def test_pinned_imports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            core_git, os_git = Path(folder, "core"), Path(folder, "os")

            def commit(where: Path, files: dict[str, str]) -> str:
                git = ["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                       "-c", "commit.gpgsign=false"]
                where.mkdir(exist_ok=True)
                subprocess.run([*git, "init", "-q"], check=True)
                for name, text in files.items():
                    Path(where, name).parent.mkdir(parents=True, exist_ok=True)
                    Path(where, name).write_text(text, encoding="utf-8")
                subprocess.run([*git, "add", "."], check=True)
                subprocess.run([*git, "commit", "-qm", "synthetic"], check=True)
                return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True,
                                      text=True).stdout.strip()

            old = commit(core_git, {"specs/a.json": "1", "specs/b.json": "1"})
            new = commit(core_git, {"specs/b.json": "2"})
            a = f"{sha256(b'1')[7:]}  upstream/specs/a.json\n"
            b = f"{sha256(b'1')[7:]}  upstream/specs/b.json\n"
            pin = {"p/PIN": f"# synthetic\ncommit={old}\n", "p/SHA256SUMS": a + b, "p/upstream/specs/a.json": "1",
                   "p/upstream/specs/b.json": "1"}
            os_commit = commit(os_git, pin)
            before, after, differ = pinned(core_git, os_git, os_commit, "p", new, created_at=NOW)
            self.assertEqual(differ, ["specs/b.json"])
            self.assertEqual({item["revision"] for item in consumed(before, "os:p")}, {old})
            self.assertEqual({item["revision"] for item in consumed(after, "os:p")}, {new})
            self.assertEqual({item["status"] for item in consumed(before, "os:p")}, {"MERGED"})
            nodes = {item["id"]: item for item in verify_graph(before)["nodes"]}
            self.assertEqual(nodes["os:p/PIN"]["digest"], sha256(pin["p/PIN"].encode()))
            self.refused("moving_reference", pinned, core_git, os_git, "main", "p", new, created_at=NOW)
            for checksums in (a, a + b + b, a + b.replace("b.json", "missing.json")):
                bad = commit(os_git, {**pin, "p/SHA256SUMS": checksums})
                self.refused("import_inventory_mismatch", pinned, core_git, os_git, bad, "p", new, created_at=NOW)
            # The two commits swapped: the pin is then not part of the later history.
            backwards = commit(os_git, {"p/PIN": f"commit={new}\n", "p/upstream/specs/b.json": "2",
                                        "p/SHA256SUMS": a + f"{sha256(b'2')[7:]}  upstream/specs/b.json\n"})
            found, _, _ = pinned(core_git, os_git, backwards, "p", old, created_at=NOW)
            self.assertEqual({item["status"] for item in consumed(found, "os:p")}, {"UNKNOWN"})
            forged = commit(os_git, {"p/upstream/specs/b.json": "3"})
            self.refused("imported_bytes_differ", pinned, core_git, os_git, forged, "p", new, created_at=NOW)
            moving = commit(os_git, {"p/PIN": "commit=main\n"})
            self.refused("moving_reference", pinned, core_git, os_git, moving, "p", new, created_at=NOW)


if __name__ == "__main__":
    unittest.main()
