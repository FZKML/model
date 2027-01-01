"""Isolated worktrees, patch scope, repair evidence and cleanup (#23)."""

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import patches.worktree
from broker_support import NEXT, REPOSITORY, SOON
from fzkml_common import canonical, load
from patch_support import FILES, FIXED, PatchWorld, make_repository, run_git
from patches import compare, is_protected, replay
from patches.evidence import outcomes
from patches.protected import OWN_REPOSITORY
from support import ContractTest, copy, reseal
from trust_support import T1


def snapshot(directory: Path) -> dict[str, bytes]:
    return {str(p.relative_to(directory)): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


class Patches(ContractTest):
    def setUp(self) -> None:
        self.world = PatchWorld()
        self.addCleanup(self.world.close)
        self.repairs = self.world.repairs


class Checkout(Patches):
    def test_exact_bytes_without_history_or_side_effects(self) -> None:
        before = snapshot(self.world.source)
        worktree = self.world.worktree()
        self.assertEqual(snapshot(worktree.files), FILES)
        self.repairs.close(worktree, T1)
        self.assertEqual(snapshot(self.world.source), before)
        self.assertEqual(self.repairs.workspaces.leftovers(), [])

    def test_needs_a_live_write_lease_on_the_current_commit(self) -> None:
        self.refused("operation_not_allowed", self.repairs.open, self.world.lease("second"), T1)
        lease = self.world.write_lease()
        self.refused("lease_expired", self.repairs.open, lease, SOON)
        self.world.heads[REPOSITORY] = NEXT
        self.refused("stale_base", self.repairs.open, lease, T1)
        self.assertEqual(self.repairs.workspaces.leftovers(), [])

    def test_the_lease_must_allow_patches(self) -> None:
        lease = self.world.write_lease(operations=["run_worker"], worker_profile="testing")
        self.refused("operation_not_allowed", self.world.repairs.open, lease, T1)

    def test_one_worktree_per_lease(self) -> None:
        worktree = self.world.worktree()
        self.refused("workspace_reused", self.repairs.open, worktree.lease_id, T1)
        self.repairs.close(worktree, T1)
        self.assertEqual(snapshot(self.repairs.open(worktree.lease_id, T1).files), FILES)

    def test_dirty_base(self) -> None:
        source = self.world.source
        run_git(source, "config", "core.bare", "false")
        run_git(source, "config", "core.autocrlf", "false")
        (source / ".git" / "info" / "attributes").write_text("* -text -ident -filter\n")
        run_git(source, "checkout", "-f", "main")
        clean = self.world.worktree()
        self.repairs.close(clean, T1)
        self.world.end(clean.lease_id)
        for path, content in (("src/sum.py", b"changed"), ("untracked.txt", b"new")):
            with self.subTest(path):
                (source / path).write_bytes(content)
                lease = self.world.write_lease()
                self.refused("dirty_base", self.repairs.open, lease, T1)
                self.assertEqual(self.repairs.workspaces.leftovers(), [])
                self.world.end(lease)
                run_git(source, "clean", "-fdq")
                run_git(source, "checkout", "-f", "main")

    def test_source_that_could_run_code(self) -> None:
        for name in ("filter.synthetic.clean", "core.fsmonitor", "core.sshCommand", "alias.status",
                     "include.path", "diff.external", "core.hooksPath",
                     "protocol.ext.allow", "remote.origin.promisor", "extensions.partialClone"):
            with self.subTest(name):
                run_git(self.world.source, "config", name, "touch /tmp/should-not-exist")
                lease = self.world.write_lease()
                self.refused("unsafe_configuration", self.repairs.open, lease, T1)
                run_git(self.world.source, "config", "--unset", name)
                self.world.end(lease)

    def test_settings_of_a_submodule_are_never_used(self) -> None:
        source, marker = self.world.source, self.world.directory.parent / "marker"
        run_git(source, "config", "core.bare", "false")
        (source / ".git" / "info" / "attributes").write_text("* -text -ident -filter\n")
        run_git(source, "checkout", "-f", "main")
        inner = source / "inner"
        make_repository(inner, {"a.py": b"1\n", ".gitattributes": b"*.py filter=synthetic\n"})
        run_git(inner, "config", "core.bare", "false")
        run_git(inner, "checkout", "-f", "main")
        link = f"160000,{run_git(inner, 'rev-parse', 'HEAD')},inner"
        run_git(source, "update-index", "--add", "--cacheinfo", link)
        run_git(source, "commit", "-q", "-m", "submodule")
        self.world.base = self.world.heads[REPOSITORY] = run_git(source, "rev-parse", "HEAD")
        run_git(inner, "config", "filter.synthetic.clean", f"sh -c 'touch {marker}; cat'")
        # A new time stamp makes git read the file again.
        os.utime(inner / "a.py", (1, 1))
        self.refused("link_escape", self.repairs.open, self.world.write_lease(), T1)
        self.assertFalse(marker.exists())

    def test_links_in_the_base_become_plain_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "linked"
            base = make_repository(source, links={"src/link": "/etc/passwd"})
            self.world.base = self.world.heads[REPOSITORY] = base
            self.repairs.sources[REPOSITORY] = source  # type: ignore[index]
            worktree = self.world.worktree()
            path = worktree.files / "src/link"
            self.assertEqual((path.is_symlink(), path.read_bytes()), (False, b"/etc/passwd"))
            path.write_bytes(b"/etc/shadow")
            self.refused("link_escape", self.repairs.capture, worktree)


class Scope(Patches):
    def captured(self, edit: Callable[[Path], object]) -> Callable[[], object]:
        worktree = self.world.worktree()
        self.addCleanup(self.repairs.close, worktree, T1)
        edit(worktree.files)
        self.world.end(worktree.lease_id)
        return lambda: self.repairs.capture(worktree)

    def test_what_a_change_may_not_contain(self) -> None:
        outside = self.world.directory.parent / "outside"
        outside.write_text("private")

        def redirect(files: Path) -> None:
            (files / "src/sum.py").unlink()
            (files / "src/other.py").unlink()
            (files / "src").rmdir()
            (files / "src").symlink_to(self.world.directory.parent)

        for name, code, edit in (
            ("link", "link_escape", lambda f: (f / "src/new").symlink_to(outside)),
            ("directory link", "link_escape", redirect),
            ("hard link", "link_escape", lambda f: os.link(outside, f / "src/new")),
            ("pipe", "implicit_change", lambda f: os.mkfifo(f / "src/pipe")),
            ("nested repository", "implicit_change", lambda f: run_git(f / "src", "init", "-q", "inner")),
            ("fake git file", "implicit_change", lambda f: (f / ".git").write_text("gitdir: /etc")),
            ("ignored file", "implicit_change", lambda f: (f / "src/hidden.log").write_text("x")),
            ("executable", "mode_change", lambda f: (f / "src/sum.py").chmod(0o755)),
            ("new executable", "mode_change", lambda f: ((f / "src/run").touch(), (f / "src/run").chmod(0o755))),
            ("outside the lease", "path_escape", lambda f: (f / "docs/new.md").write_text("x")),
            ("workflow", "path_escape", lambda f: (f / ".github/workflows/checks.yml").write_text("x")),
            ("unclear name", "path_escape", lambda f: (f / "src/a\u202eb.py").write_text("x")),
            ("nothing", "empty_patch", lambda f: None),
        ):
            with self.subTest(name):
                self.refused(code, self.captured(edit))

    def test_an_editor_cannot_reach_git(self) -> None:
        worktree = self.world.worktree()
        self.assertEqual([path for path in worktree.files.rglob("*") if ".git" == path.name], [])
        self.assertNotIn(worktree.files, (worktree.workspace / "git").parents)

    def test_protected_paths(self) -> None:
        for path in (".github/workflows/a.yml", ".GitHub/workflows/a.yml", "CODEOWNERS", "docs/CODEOWNERS", "AGENTS.md",
                     "src/.gitattributes", ".claude/settings.json", "sub/claude.md", "tests/conftest.py"):
            self.assertTrue(is_protected(path), path)
        self.assertFalse(is_protected("src/sum.py"))
        self.assertTrue(is_protected("src/sum.py", ("src",)))
        self.assertTrue(is_protected("src/.claude/settings.json"))

    def test_adding_protected_paths_removes_none(self) -> None:
        own = "github.com/fzkml/model"
        extended = type(self.repairs)(
            self.world.broker, self.world.directory.parent / "more", {}, {own: ("docs/extra",), REPOSITORY: ("src",)})
        for path in (
            "docs/extra/a.md", "src/broker/broker.py", "src/source_identity/paths.py",
            "src/task_pipeline/pipeline.py", "SRC/Task_Pipeline/Proposing.py", "schemas/common/a.json",
        ):
            self.assertTrue(is_protected(path, extended.protected[own]), path)
        self.assertFalse(is_protected("src/task_pipeline_tools/test.py", extended.protected[own]))
        self.assertEqual(extended.protected[REPOSITORY], ("src",))

    def test_names_that_collide_on_some_file_systems(self) -> None:
        for path in ("src/SUM.py", "SRC/new.py"):
            with self.subTest(path):
                worktree = self.world.worktree(path.split("/")[0])
                target = worktree.files / path
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(b"")
                self.refused("path_escape", self.repairs.capture, worktree)
                self.repairs.close(worktree, T1)
                self.world.end(worktree.lease_id)

    def test_workflow_edit_needs_its_own_review(self) -> None:
        world = self.world
        worktree = world.worktree(".github", "src")
        (worktree.files / ".github/workflows/checks.yml").write_text("name: weaker\n")
        change = self.repairs.capture(worktree)
        self.refused("protected_path", world.submit, worktree)
        resource = {"id": "synthetic:task:1", "digest": change.digest}
        for code, review in (
            ("reviewer_not_independent", world.approve("edit_protected_path", resource, "same_author")),
            ("review_mismatch", world.approve("accept_patch", resource)),
            ("review_mismatch", world.approve("edit_protected_path", {**resource, "digest": "sha256:" + "0" * 64})),
            ("review_not_passed", world.approve("edit_protected_path", resource, outcome="FAIL")),
        ):
            with self.subTest(code):
                self.refused(code, world.submit, worktree, policy_review=review)
        review = world.approve("edit_protected_path", resource)
        record, _ = world.submit(worktree, policy_review=review)
        self.assertEqual(record["payload"]["policy_review"], review["record"]["envelope"]["digest"])

    def test_pipeline_edit_requires_review_of_its_exact_diff(self) -> None:
        world = self.world
        self.repairs.protected[REPOSITORY] = OWN_REPOSITORY["github.com/fzkml/model"]
        worktree = world.worktree("src")
        target = worktree.files / "src/task_pipeline/pipeline.py"
        target.parent.mkdir()
        target.write_text("# synthetic pipeline\n")
        change = self.repairs.capture(worktree)
        self.refused("protected_path", world.submit, worktree)
        review = world.approve("edit_protected_path", {"id": "synthetic:task:1", "digest": change.digest})
        record, diff = world.submit(worktree, policy_review=review)
        self.assertEqual(record["payload"]["policy_review"], review["record"]["envelope"]["digest"])
        replay(world.source, world.base, diff, {
            "base_tree": change.base_tree, "new_tree": change.new_tree, "diff": change.digest,
        })


class Submitting(Patches):
    def test_repair_packet(self) -> None:
        worktree, record, diff = self.world.repaired()
        payload = record["payload"]
        self.assertEqual((payload["status"], payload["reason"], payload["attempt"]), ("PROPOSED", "repair_shown", 1))
        self.assertEqual([item["path"] for item in payload["files"]], ["src/sum.py"])
        self.assertEqual((payload["evidence"]["boundary"], record["envelope"]["decision"]["outcome"]), ("mock", "NO_DECISION"))
        self.assertIn(b"+    return a + b", diff)
        self.assertNotIn("return a", canonical(record).decode())
        # Someone else can replay it from the source, the proposal and the diff alone.
        self.repairs.close(worktree, T1)
        expected = {"diff": payload["diff"]["digest"], "new_tree": payload["new_tree"], "base_tree": payload["base_tree"]}
        replay(self.world.source, payload["base_sha"], diff, expected)
        self.refused("replay_mismatch", replay, self.world.source, payload["base_sha"], diff + b"\n", expected)
        self.refused("replay_mismatch", replay, self.world.source, payload["base_sha"], diff,
                     {**expected, "new_tree": payload["base_tree"]})

    def test_added_deleted_and_binary_files_replay(self) -> None:
        def edit(files: Path) -> None:
            (files / "src/new.bin").write_bytes(b"\x00\xff\r\n" * 9)
            (files / "src/other.py").unlink()
            (files / "src/sum.py").write_bytes(FIXED.replace(b"\n", b"\r\n"))

        _, record, diff = self.world.repaired(edit)
        payload = record["payload"]
        self.assertEqual([item["change"] for item in payload["files"]], ["added", "deleted", "modified"])
        replay(self.world.source, payload["base_sha"], diff,
               {"diff": payload["diff"]["digest"], "new_tree": payload["new_tree"], "base_tree": payload["base_tree"]})

    def test_evidence_must_show_this_repair(self) -> None:
        world = self.world
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        change = self.repairs.capture(worktree)
        good = world.before_and_after(change)
        passed, failed = {"test_add": "passed", "test_other": "passed"}, {"test_add": "failed", "test_other": "passed"}
        for reason, options in (
            ("evidence_for_another_tree", {"after": world.evidence(change.base_tree, passed)}),
            ("evidence_for_another_tree", {"before": world.evidence(change.new_tree, failed)}),
            ("evidence_not_comparable", {"after": world.evidence(change.new_tree, passed, toolchain="sha256:" + "a" * 64)}),
            ("evidence_not_comparable", {"after": world.evidence(change.new_tree, passed, fixture="sha256:" + "a" * 64)}),
            ("failure_not_reproduced", {"before": world.evidence(change.base_tree, passed)}),
            ("failure_not_reproduced", {"targets": ["test_unknown"]}), ("failure_not_reproduced", {"targets": []}),
            ("test_removed", {"after": world.evidence(change.new_tree, {"test_add": "passed"})}),
            ("failure_remains", {"after": world.evidence(change.new_tree, {**passed, "test_add": "skipped"})}),
            ("regression", {"after": world.evidence(change.new_tree, {**passed, "test_other": "skipped"})}),
        ):
            with self.subTest((reason, sorted(options))):
                self.assertEqual(self.reason(worktree, {**good, **options}), reason)

    def reason(self, worktree: Any, options: dict[str, Any]) -> str:
        change = self.repairs.capture(worktree)
        before, after = (json.loads(options[name][0])["payload"] for name in ("before", "after"))
        return compare(before, after, base_tree=change.base_tree, new_tree=change.new_tree,
                       targets=options.get("targets", ["test_add"]))

    def test_failed_attempts_stay_in_the_history(self) -> None:
        world = self.world
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(b"def add(a, b):\n    return 0\n")
        change = self.repairs.capture(worktree)
        still = {"test_add": "failed", "test_other": "passed"}
        first, _ = world.submit(worktree, before=world.evidence(change.base_tree, still), after=world.evidence(change.new_tree, still))
        self.refused("not_proposed", self.repairs.approved, first, None, T1)
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        second, _ = world.submit(worktree)
        self.assertEqual([(r["payload"]["status"], r["payload"]["reason"], r["payload"]["attempt"]) for r in (first, second)],
                         [("REJECTED", "failure_remains", 1), ("PROPOSED", "repair_shown", 2)])
        self.assertEqual(len(world.store.records.history("repair.proposal")), 2)
        self.refused("stale_revision", self.repairs.approved, first, None, T1)

    def test_evidence_needs_its_worker_run(self) -> None:
        world = self.world
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        change = self.repairs.capture(worktree)
        good = world.before_and_after(change)
        self.refused("evidence_without_run", world.submit, worktree, **{**good, "after": (good["after"][0], good["before"][1])})
        forged = copy(good["after"][1])
        forged["payload"]["reason"] = "edited"
        self.refused("evidence_without_run", world.submit, worktree, **{**good, "after": (good["after"][0], reseal(forged))})

    def test_evidence_is_of_the_right_kind_and_in_order(self) -> None:
        world = self.world
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        good = world.before_and_after(self.repairs.capture(worktree))
        run = good["after"][1]
        self.refused("wrong_record_kind", world.submit, worktree, **{**good, "after": (canonical(run), run)})
        tests = load(good["after"][0])["payload"]["tests"]
        for listed in (tests[::-1], [tests[0], tests[0]]):
            self.refused("unsorted_set", outcomes, {"tests": listed})

    def test_an_unknown_repository_and_a_base_that_is_no_commit(self) -> None:
        world = self.world
        lease = world.write_lease()
        with mock.patch.dict(self.repairs.sources, clear=True):
            self.refused("unknown_repository", self.repairs.open, lease, T1)
        world.end(lease)
        world.base = world.heads[REPOSITORY] = run_git(world.source, "rev-parse", "HEAD^{tree}")
        self.refused("unknown_base", world.worktree)
        self.assertEqual(self.repairs.workspaces.leftovers(), [])

    def test_limits(self) -> None:
        for name, code in (
            ("MAX_FILES", "too_many_files"), ("MAX_ENTRIES", "too_many_files"), ("MAX_DIFF_BYTES", "diff_too_large"),
        ):
            with self.subTest(name):
                world = PatchWorld()
                self.addCleanup(world.close)
                worktree = world.worktree()
                (worktree.files / "src/sum.py").write_bytes(FIXED)
                with mock.patch.object(patches.worktree, name, 0):
                    self.refused(code, world.repairs.capture, worktree)

    def test_decision_is_for_this_diff(self) -> None:
        world = self.world
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        change = self.repairs.capture(worktree)
        decision = world.permit(worktree, change)
        (worktree.files / "src/sum.py").write_bytes(FIXED + b"# more\n")
        self.refused("resource_mismatch", world.submit, worktree, decision=decision)
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        self.refused("implicit_change", world.submit, worktree, decision=world.permit(worktree, change, paths=["src/other.py"]))
        small = world.permit(worktree, change, ceiling={**dict.fromkeys(("cpu_seconds", "tokens", "output_bytes", "cost_microunits"), 0), "actions": 1})
        self.refused("exceeds_grant", world.submit, worktree, decision=small)
        self.refused("test_map_incomplete", world.submit, worktree, decision=decision, test_map={})

    def test_concurrent_update_and_stale_writer(self) -> None:
        world = self.world
        worktree = world.worktree()
        (worktree.files / "src/sum.py").write_bytes(FIXED)
        change = self.repairs.capture(worktree)
        evidence, decision = world.before_and_after(change), world.permit(worktree, change)
        world.heads[REPOSITORY] = NEXT
        self.assertFalse(world.patch(worktree.lease_id, subject=change.digest).allowed)
        self.refused("stale_base", world.submit, worktree, decision=decision, **evidence)
        world.heads[REPOSITORY] = world.base
        decision = world.permit(worktree, change)
        world.end(worktree.lease_id)
        # The same paths now belong to another writer.
        world.write_lease(who="second")
        self.refused("lease_ended", world.submit, worktree, decision=decision, **evidence)
        self.assertEqual(world.store.records.history("repair.proposal"), [])

    def test_risks_are_listed(self) -> None:
        def edit(files: Path) -> None:
            (files / "src/sum.py").write_bytes(FIXED)
            (files / "src/Cargo.toml").write_text("[package]\n")

        _, record, _ = self.world.repaired(edit, test_map={"src/sum.py": ["test_add"], "src/Cargo.toml": []})
        self.assertEqual((record["payload"]["status"], record["payload"]["reason"]), ("REJECTED", "dependency_not_reviewed"))
        self.assertEqual(record["payload"]["residual_risks"], [
            "No test covers src/Cargo.toml", "Dependency files changed. Their source and licence rest on the review"])


class Approving(Patches):
    def test_approval_fits_one_diff_and_base(self) -> None:
        world = self.world
        worktree, record, _ = world.repaired()
        resource = self.repairs.resource(record)
        review = world.approve("accept_patch", resource)
        self.assertEqual(self.repairs.approved(record, review, T1).id, "reviewer:one")
        self.refused("review_missing", self.repairs.approved, record, None, T1)
        self.refused("reviewer_not_independent", self.repairs.approved, record,
                     world.approve("accept_patch", resource, "same_author"), T1)
        world.heads[REPOSITORY] = NEXT
        self.refused("stale_base", self.repairs.approved, record, review, T1)
        world.heads[REPOSITORY] = world.base
        (worktree.files / "src/sum.py").write_bytes(FIXED + b"# later\n")
        later, _ = world.submit(worktree)
        self.refused("stale_revision", self.repairs.approved, record, review, T1)
        self.refused("review_mismatch", self.repairs.approved, later, review, T1)


    def test_revoking_anything_a_proposal_rests_on(self) -> None:
        def named(world: PatchWorld) -> dict[str, str]:
            runs = world.store.records.history("worker.run")
            return {
                "decision": decision["envelope"]["digest"], "review": review["record"]["envelope"]["digest"],
                "image": runs[-1]["payload"]["image"], "run": runs[-1]["envelope"]["digest"],
                "evidence": evidence["after"][0]["envelope"]["digest"],
            }

        for when in ("before submitting", "before approving"):
            for name in ("decision", "review", "image", "run", "evidence"):
                with self.subTest((when, name)):
                    world = PatchWorld()
                    self.addCleanup(world.close)
                    worktree = world.worktree(".github")
                    (worktree.files / ".github/workflows/checks.yml").write_text("name: better\n")
                    change = world.repairs.capture(worktree)
                    both = world.before_and_after(change)
                    evidence = {key: (load(output), run) for key, (output, run) in both.items()}
                    decision = world.permit(worktree, change)
                    review = world.approve("edit_protected_path", {"id": "synthetic:task:1", "digest": change.digest})
                    options = {**both, "decision": decision, "policy_review": review}
                    if when == "before submitting":
                        world.store.revoke(named(world)[name])
                        self.refused("revoked", world.submit, worktree, **options)
                        continue
                    record, _ = world.submit(worktree, **options)
                    approval = world.approve("accept_patch", world.repairs.resource(record))
                    self.assertEqual(world.repairs.approved(record, approval, T1).id, "reviewer:one")
                    world.store.revoke(named(world)[name])
                    self.refused("revoked", world.repairs.approved, record, approval, T1)

    def test_only_a_proposal_can_be_approved(self) -> None:
        self.world.worktree()
        opened = self.world.store.records.history("repair.worktree")[-1]
        self.refused("not_proposed", self.world.repairs.approved, opened, None, T1)

    def test_a_revoked_proposal_cannot_be_approved(self) -> None:
        _, record, _ = self.world.repaired()
        approval = self.world.approve("accept_patch", self.repairs.resource(record))
        self.assertEqual(self.repairs.approved(record, approval, T1).id, "reviewer:one")
        self.world.store.revoke(record["envelope"]["digest"])
        self.refused("revoked", self.repairs.approved, record, approval, T1)

    def test_a_finished_lease_does_not_void_an_approval(self) -> None:
        world = self.world
        worktree, record, _ = world.repaired()
        world.end(worktree.lease_id, "writer", "release")
        review = world.approve("accept_patch", self.repairs.resource(record))
        self.assertEqual(self.repairs.approved(record, review, T1).id, "reviewer:one")

    def test_withdrawn_permission_voids_an_approval(self) -> None:
        world = self.world
        worktree, record, _ = world.repaired()
        review = world.approve("accept_patch", self.repairs.resource(record))
        world.end(worktree.lease_id)
        self.refused("revoked", self.repairs.approved, record, review, T1)


class Cleanup(Patches):
    def test_receipt(self) -> None:
        worktree = self.world.worktree()
        receipt = self.repairs.close(worktree, T1)
        self.assertEqual((receipt["payload"]["state"], worktree.workspace.exists()), ("REMOVED", False))
        self.assertEqual(self.repairs.close(worktree, T1), receipt)

    def test_interrupted_cleanup(self) -> None:
        worktree = self.world.worktree()
        with mock.patch("shutil.rmtree", side_effect=OSError):
            self.refused("cleanup_failed", self.repairs.close, worktree, T1)
            self.refused("cleanup_failed", self.repairs.recover, T1)
        head = self.world.store.records.head("repair.worktree", worktree.id)
        self.assertEqual(head["payload"]["state"], "OPEN")
        self.refused("workspace_reused", self.repairs.open, worktree.lease_id, T1)
        self.assertEqual(self.repairs.recover(T1), [worktree.id])
        self.assertEqual((self.repairs.recover(T1), worktree.workspace.exists()), ([], False))

    def test_killed_process(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = (f"{directory}/store", f"{directory}/ledger", directory)
            PatchWorld(*paths).close()
            child = os.fork()
            if child == 0:
                PatchWorld(*paths).worktree()
                os._exit(7)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 7)
            world = PatchWorld(*paths)
            self.addCleanup(world.close)
            self.assertEqual(len(world.repairs.workspaces.leftovers()), 1)
            self.assertEqual(len(world.repairs.recover(T1)), 1)
            self.assertEqual(world.repairs.workspaces.leftovers(), [])
