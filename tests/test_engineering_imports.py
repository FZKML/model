"""PIN import traces without Git, Cargo, hosted execution, or product data."""

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from engineering_support import ListedWorld, misquoted, outcome
from support import ContractTest

from engineering_query.demo import CORE, OS, request
from engineering_query.imports import checked_pin
from engineering_query.import_example import (
    ARTIFACT, CHANGED, FILES, FOLDER, KERNEL, PIN, REVIEW, SUMS, make_data, register,
)
from fzkml_common import canonical
from repo_index import MemorySource
from traceability import edge, graph


def imported(record):
    return [row for row in record["payload"]["items"] if row["kind"] == "imported_file"]


class Imports(ContractTest):
    def setUp(self):
        self.world = ListedWorld(make_data())
        self.held = register(self.world)

    def ask(self, question="regression", symbol=None, world=None, **changes):
        world = world or self.world
        asked = request(world, question, symbol, "r2", "r1", **changes)
        return world.engine.ask(world.access(), asked, world.now)

    def test_sixteen_without_cargo_two_candidate_deltas_and_no_kernel(self):
        result = self.ask()
        self.assertEqual(outcome(result), ("answered", "answered"))
        rows = imported(result)
        actual = [row for row in rows if row["status"] == "current_consumption"]
        self.assertEqual(len({row["subject"] for row in actual}), 16)
        self.assertEqual(len(actual), 64)
        changed = [row for row in rows if "candidate_bytes_changed" in row["notes"]]
        self.assertEqual({row["citation"]["path"] for row in changed}, CHANGED)
        self.assertEqual(len(changed), 2)
        self.assertEqual(len([row for row in rows if "candidate_same_bytes" in row["notes"]]), 14)
        self.assertEqual({row["status"] for row in changed}, {"hypothetical_upgrade"})
        self.assertIn("historical_if_upgraded", {row["status"] for row in rows})
        self.assertIn("requalify_if_upgraded", {row["status"] for row in rows})
        self.assertNotIn(KERNEL, [row["citation"]["path"] for row in result["payload"]["items"]])
        self.assertFalse(any("release" in row["status"] for row in rows))
        self.assertEqual(misquoted(result, self.world.data), [])
        self.assertEqual(canonical(result), canonical(self.ask()))

    def test_reloads_exact_source_for_all_pin_import_citations(self):
        reads = []
        original = MemorySource.blob

        def read(source, oid):
            reads.append((source.repo_id, source.commit, oid))
            return original(source, oid)

        with patch.object(MemorySource, "blob", read):
            self.ask()  # Fill both the view and line caches.
            reads.clear()
            rows = imported(self.ask())
        self.assertTrue(rows)
        for row in rows:
            cited = row["citation"]
            self.assertIn((cited["repository"], cited["commit"], cited["blob"]), reads)

    def test_same_names_require_an_exact_repository_and_copied_path(self):
        self.assertEqual(outcome(self.ask("affected", "normalize")), ("abstained", "ambiguous_symbol"))
        def locate(repo, version, path):
            rev = self.world.workspace.get(repo, self.world.commits[repo, version])
            view = self.world.workspace.view(rev, frozenset(rev.identities))
            return next(row["key"] for row in view.index.find("normalize") if row["path"] == path)

        key = locate(CORE, "r2", FILES[0])
        for question in ("dependencies", "affected", "regression"):
            rows = imported(self.ask(question, key))
            self.assertTrue(rows, question)
            self.assertEqual({row["subject"] for row in rows}, {rows[0]["subject"]})
            self.assertIn(f"{FOLDER}/upstream/{FILES[0]}", {row["citation"]["path"] for row in rows})
        self.assertFalse(imported(self.ask("affected", locate(OS, "r1", KERNEL))))

    def test_denied_half_of_relation_does_not_emit_the_other_half_or_hidden_review(self):
        for repo, path in ((CORE, FILES[1]), (OS, f"{FOLDER}/upstream/{FILES[2]}"), (OS, REVIEW)):
            self.world.withdraw_right(repo, path)
        result = self.ask()
        rows = imported(result)
        self.assertTrue(rows)
        forbidden = {FILES[1], FILES[2], f"{FOLDER}/upstream/{FILES[1]}",
                     f"{FOLDER}/upstream/{FILES[2]}", REVIEW}
        self.assertFalse(forbidden & {row["citation"]["path"] for row in rows})
        self.assertFalse(any(row["status"] == "historical_if_upgraded" for row in rows))
        self.world.withdraw_right(OS, PIN)
        self.assertFalse(imported(self.ask()))

    def test_graph_change_revoked_graph_revision_withdrawal_and_right_loss_fail_replay(self):
        ask = request(self.world, "regression", None, "r2", "r1")
        for change in (
            lambda w: register(w, stale=True),
            lambda w: w.workspace.withdraw(CORE, w.commits[CORE, "r1"]),
            lambda w: w.withdraw_right(OS, SUMS),
        ):
            world = ListedWorld(make_data())
            register(world)
            snapshot = world.engine.ask(world.access(), ask, world.now)
            world.engine.check(world.access(), ask, snapshot, world.now)
            change(world)
            self.refused("stale_answer", world.engine.check, world.access(), ask, snapshot, world.now)
        digest = self.held.record["envelope"]["digest"]
        with patch.object(self.world.store, "is_revoked", side_effect=lambda value: value == digest):
            self.assertFalse(imported(self.ask()))

    def test_graph_revoked_between_retrieval_and_rendering_leaves_no_import(self):
        access = self.world.access()
        original_hold = access.hold
        asked = request(self.world, "regression", None, "r2", "r1")
        self.assertTrue(imported(self.world.engine.ask(access, asked, self.world.now)))
        digest = self.held.record["envelope"]["digest"]

        @contextmanager
        def withdraw(operations, identities, now):
            if not self.world.store.is_revoked(digest):
                self.world.store.revoke(digest)
            with original_hold(operations, identities, now):
                yield

        with patch.object(access, "hold", side_effect=withdraw):
            found = self.world.engine.ask(access, asked, self.world.now)
        self.assertFalse(imported(found))
        self.assertNotIn(digest.encode(), canonical(found))

    def test_conflicting_pin_graph_or_ambiguous_pin_do_not_render(self):
        register(self.world, core_label="r2")
        self.assertFalse(imported(self.ask()))
        for pins in ([f"repository=https://{CORE}", f"commit={'a' * 40}", f"commit={'b' * 40}"],
                     [f"repository=https://{CORE}", "commit=main"],
                     ["repository=https://example.invalid/synthetic/other", f"commit={'a' * 40}"]):
            world = ListedWorld(make_data(pin_lines=pins))
            register(world)
            self.assertFalse(imported(self.ask(world=world)))

    def test_historical_github_pin_spelling_matches_the_canonical_repository(self):
        upstream = "github.com/example-synthetic/core"
        old = self.world.commits[CORE, "r1"]
        world = ListedWorld(make_data(
            pin_lines=["repository=https://github.com/Example-Synthetic/Core", f"commit={old}"]))
        held = register(world)
        revision = world.workspace.get(OS, world.commits[OS, "r1"])
        assert revision is not None
        visible = world.workspace.view(revision, frozenset(revision.identities))
        self.assertIsNone(checked_pin(held, visible, lambda digest: False))
        found = checked_pin(replace(held, upstream=upstream), visible, lambda digest: False)
        self.assertIsNotNone(found)
        self.assertEqual(found.upstream, old)

    def test_bytes_that_disagree_with_the_pin_do_not_become_a_candidate_upgrade(self):
        world = ListedWorld(make_data(drift=True))
        register(world)
        rows = [row for row in imported(self.ask(world=world)) if "imported_bytes_differ" in row["notes"]]
        self.assertEqual(len(rows), 4)
        self.assertEqual({row["status"] for row in rows}, {"unknown"})
        self.assertEqual({row["subject"] for row in rows}, {rows[0]["subject"]})

    def test_removed_import_is_cited_as_a_manifest_change(self):
        world = ListedWorld(make_data(drop=True))
        register(world)
        register(world, "r2")
        asked = request(world, "regression", None, "r2", "r1")
        asked["repositories"][1] = {
            "id": OS, "commit": world.commits[OS, "r2"], "base": world.commits[OS, "r1"],
        }
        rows = imported(self.ask(world=world, repositories=asked["repositories"]))
        removed = [row for row in rows if row["status"] == "removed_from_import_manifest"]
        self.assertEqual({row["citation"]["path"] for row in removed}, {PIN, SUMS})
        self.assertEqual({row["citation"]["commit"] for row in removed}, {world.commits[OS, "r2"]})
        old = [row for row in rows if row["status"] == "previous_consumption"]
        self.assertEqual(len(old), 4)
        self.assertEqual({row["subject"] for row in old}, {removed[0]["subject"]})

    def test_actual_repin_records_both_immutable_relations(self):
        world = ListedWorld(make_data(repin=True))
        register(world)
        register(world, "r2", core_label="r2")
        repositories = request(world, "regression", None, "r2", "r1")["repositories"]
        repositories[1].update(commit=world.commits[OS, "r2"], base=world.commits[OS, "r1"])
        answer = self.ask(world=world, repositories=repositories)
        rows = imported(answer)
        self.assertEqual(len([row for row in rows if row["status"] == "previous_consumption"]), 64)
        self.assertEqual(len([row for row in rows if row["status"] == "current_consumption"]), 64)
        self.assertNotIn("hypothetical_upgrade", {row["status"] for row in rows})
        deltas = [row for row in answer["payload"]["findings"] if row["code"] == "imported_copy_changed"]
        self.assertEqual(len(deltas), 2)
        for row in deltas:
            matching = [item for item in rows if item["subject"] == row["subject"]]
            self.assertEqual(len(matching), 8)
            self.assertEqual({item["citation"]["commit"] for item in matching},
                             {world.commits[repo, label] for repo in (CORE, OS) for label in ("r1", "r2")})

    def test_inaccessible_intermediate_scope_does_not_connect_review(self):
        self.world.withdraw_right(OS, "tests/pilot.txt")
        rows = imported(self.ask())
        self.assertTrue(rows)
        self.assertFalse(any("historical_if_upgraded" == row["status"] for row in rows))

    def test_overlapping_import_roots_are_refused(self):
        self.refused("ambiguous_import_mapping", self.world.workspace.register_imports,
                     self.world.commits[OS, "r1"], replace(self.held, folder=f"{FOLDER}/upstream/nested"))
        self.assertTrue(imported(self.ask()))

    def test_graph_with_no_declared_file_edge_has_no_import_for_that_file(self):
        held = self.held.record
        payload = held["payload"]
        dropped = edge(ARTIFACT, f"core:{FILES[1]}")
        updated = graph(payload["nodes"], [row for row in payload["edges"] if row != dropped],
                        created_at=self.world.now, subject="synthetic:dropped-edge")
        self.world.workspace.register_imports(self.world.commits[OS, "r1"], replace(self.held, record=updated))
        self.assertFalse(any(row["citation"]["path"] == FILES[1] for row in imported(self.ask())))

    def test_answer_item_limit_drops_incomplete_import_groups(self):
        with patch("engineering_query.answers.MAX_ITEMS", 17):
            rows = imported(self.ask())
        groups = {}
        for row in rows:
            groups.setdefault(row["subject"], set()).update(row["notes"])
        self.assertTrue(groups)
        for notes in groups.values():
            self.assertTrue({"pin_manifest", "import_checksum", "upstream_file", "imported_copy"} <= notes)
