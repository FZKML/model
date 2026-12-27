"""Source identity, duplicates, moved references and path ambiguity (#8)."""

from fzkml_common import ContractError, Ledger, load
from fzkml_common.schema import ROOT
from source_identity import (
    Registry, check_members, expect_identity, git_object_id, member_path, verify_identity,
)
from source_support import OBSERVER, artifact, commit_content, git, identity, member, repository, subject
from support import ContractTest, copy, reseal

ORIGIN = "https://git.invalid/alpha"
T1, T2 = "2030-01-02T00:00:00Z", "2030-01-03T00:00:00Z"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class Identity(ContractTest):
    def test_git_object_ids_match_git(self) -> None:
        self.assertEqual(git_object_id("blob", b""), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        self.assertEqual(git_object_id("tree", b""), EMPTY_TREE)
        self.assertEqual(
            git_object_id("blob", b"", "sha256"),
            "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813",
        )

    def test_generated_vectors_verify(self) -> None:
        for path in sorted((ROOT / "tests/fixtures/source/valid").glob("*.json")):
            if path.stem not in ("occurrence", "resolution"):
                with self.subTest(path.stem):
                    verify_identity(load(path.read_bytes()))

    def test_ids_are_deterministic_and_ignore_the_observer(self) -> None:
        first, later = artifact(b"x"), artifact(b"x", at=T1, purpose="storage")
        self.assertEqual(subject(first), subject(later))
        for changed in (
            artifact(b"y"), artifact(b"x", name="other"), artifact(b"x", revision="r2"),
            artifact(b"x", owner="org:beta"), artifact(b"x", ecosystem="other"),
            artifact(b"x", artifact_class="model"),
        ):
            self.assertNotEqual(subject(first), subject(changed))

    def test_expected_identity_equals_the_acquired_one(self) -> None:
        real = artifact(b"x")
        fields = {k: real["payload"][k] for k in ("type", "ecosystem", "owner", "locator", "revision")}
        fields.update(actor=OBSERVER, purpose="acquisition", observed_at=T1, policy_epoch=0)
        expected = expect_identity(**real["payload"]["artifact"], **fields)
        self.assertEqual(subject(expected), subject(real))
        self.refused(
            "identity_needs_bytes", expect_identity, digest="sha256:" + "0" * 64, size=1,
            **{**fields, "type": "git_blob"},
        )

    def test_same_bytes_as_commit_tree_and_blob_are_different_objects(self) -> None:
        repo = repository()
        ids = {subject(git(kind, b"", repo)) for kind in ("commit", "tree", "blob")}
        self.assertEqual(len(ids), 3)

    def test_claimed_values_are_recomputed(self) -> None:
        record = copy(artifact(b"x"))
        record["payload"]["artifact"]["digest"] = "sha256:" + "0" * 64
        self.refused("identity_mismatch", verify_identity, reseal(record))
        record = copy(git("blob", b"x", repository()))
        record["payload"]["native_digest"]["value"] = "0" * 40
        self.refused("native_digest_mismatch", verify_identity, reseal(record))

    def test_floating_revisions(self) -> None:
        for name in ("latest", "HEAD", "main", "Stable"):
            self.refused("floating_revision", artifact, b"x", revision=name)

    def test_a_repository_has_one_spelling(self) -> None:
        def build(host: str, number: str, revision: str) -> object:
            return identity("repository", {"host": host, "repository_id": number}, revision, None)
        build("git.invalid", "1001", "id:1001")
        self.refused("repository_revision_mismatch", build, "git.invalid", "1001", "id:1002")
        self.refused("schema_violation", build, "git.invalid", "01001", "id:01001")
        for host in ("git.invalid.", "git..invalid", "-git.invalid", "git-.invalid", "a" * 254):
            self.refused("schema_violation", build, host, "1001", "id:1001")

    def test_origin_cannot_carry_credentials(self) -> None:
        registry = Registry(Ledger())
        for origin in (
            "https://user:pass@git.invalid/x", "https://git.invalid/x?token=1",
            "http://git.invalid/x", "file:///etc/passwd", "https://git.invalid/x#y",
        ):
            with self.subTest(origin):
                self.refused(
                    "schema_violation", registry.observe, artifact(b"x"), origin=origin, audience="public"
                )
        self.assertEqual(registry.ledger.count("source.identity"), 0)


class Observing(ContractTest):
    def setUp(self) -> None:
        self.registry = Registry(Ledger())
        self.addCleanup(self.registry.ledger.close)

    def see(self, record: object, **changes: object) -> dict:  # type: ignore[type-arg]
        options = {"origin": ORIGIN, "audience": "public", **changes}
        return self.registry.observe(record, **options)  # type: ignore[arg-type]

    def test_moved_tag_changes_the_revision(self) -> None:
        repo = repository()
        self.see(repo)
        old = git("commit", commit_content(EMPTY_TREE, "one"), repo)
        new = git("commit", commit_content(EMPTY_TREE, "two"), repo, at=T1)
        tag = {"requested_ref": "refs/tags/v1"}
        self.assertEqual(self.see(old, **tag)["payload"]["status"], "consistent")
        moved = self.see(new, **tag)
        self.assertEqual(moved["payload"]["status"], "moved_ref")
        self.assertNotEqual(old["payload"]["revision"], moved["payload"]["revision"])
        targets = [i["id"] for i in moved["envelope"]["inputs"] if i["role"] == "previous_target"]
        self.assertEqual(targets, [subject(old)])
        # Both commits stay valid objects. Only the name moved.
        self.registry.require(subject(old))
        self.registry.require(subject(new))
        # The same tag name under another origin is a different alias.
        elsewhere = self.see(old, origin="https://mirror.invalid/alpha", **tag)
        self.assertEqual(elsewhere["payload"]["status"], "consistent")

    def test_changed_bytes_block_both_versions(self) -> None:
        first, second = artifact(b"one"), artifact(b"two", at=T1)
        self.see(first)
        self.registry.require(subject(first), b"one")
        self.assertEqual(self.see(second)["payload"]["status"], "changed_bytes")
        for record in (first, second):
            self.refused("source_conflict", self.registry.require, subject(record))

    def test_conflicting_metadata(self) -> None:
        first = artifact(b"one")
        self.see(first)
        second = copy(first)
        second["payload"]["artifact"]["size"] = 999
        self.assertEqual(self.see(reseal(second))["payload"]["status"], "conflicting_metadata")
        self.refused("source_conflict", self.registry.require, subject(first))

    def test_same_bytes_under_two_owners_stay_separate(self) -> None:
        ours, theirs = artifact(b"same"), artifact(b"same", owner="org:beta")
        self.see(ours)
        self.see(theirs, origin="https://git.invalid/beta")
        found = self.registry.duplicates(ours["payload"]["artifact"]["digest"])
        self.assertEqual({item["payload"]["owner"] for item in found}, {"org:alpha", "org:beta"})
        self.assertNotEqual(subject(ours), subject(theirs))
        self.registry.require(subject(ours), b"same")
        self.registry.require(subject(theirs), b"same")

    def test_two_places_that_disagree_about_one_revision(self) -> None:
        ours = artifact(b"one")
        self.see(ours)
        self.see(ours, origin="https://mirror.invalid/alpha")
        self.registry.require(subject(ours), b"one")
        theirs = artifact(b"two")
        self.assertEqual(self.see(theirs, origin="https://mirror.invalid/alpha")["payload"]["status"], "changed_bytes")
        for record in (ours, theirs):
            self.refused("source_conflict", self.registry.require, subject(record))
        # A second place that repeats the first version does not outvote the other.
        self.see(ours, origin="https://third.invalid/alpha")
        self.refused("source_conflict", self.registry.require, subject(ours))

    def test_a_new_revision_is_a_new_object(self) -> None:
        old, new = artifact(b"one", revision="r1"), artifact(b"two", revision="r2")
        self.see(old)
        self.assertEqual(self.see(new)["payload"]["status"], "consistent")
        self.see(artifact(b"other", revision="r2"))
        self.registry.require(subject(old), b"one")
        self.refused("artifact_mismatch", self.registry.require, subject(old), b"two")
        self.refused("source_conflict", self.registry.require, subject(new))

    def test_incomplete_provenance_is_refused_whole(self) -> None:
        self.see(repository())
        blob = git("blob", b"x", repository())
        before = self.registry.ledger.count("source.identity")
        for field in blob["payload"]:
            for change in ("missing", "empty"):
                broken = copy(blob)
                if change == "missing":
                    del broken["payload"][field]
                else:
                    broken["payload"][field] = None
                with self.subTest(field=field, change=change):
                    self.refused("schema_violation", self.see, reseal(broken))
        for options in ({"origin": ""}, {"audience": ""}, {"requested_ref": ""}):
            with self.subTest(options):
                self.refused("schema_violation", self.see, blob, **options)
        self.assertEqual(self.registry.ledger.count("source.identity"), before)
        self.assertEqual(self.registry.occurrences(subject(blob)), [])
        self.refused("unknown_identity", self.registry.require, subject(blob))

    def test_refusals_quote_nothing(self) -> None:
        canary = "zebrafinch-canary-7731"
        first = artifact(b"one", name=canary)
        self.see(first)
        self.see(artifact(b"two", name=canary))
        broken = copy(first)
        broken["payload"]["owner"] = canary
        for call in (
            lambda: self.registry.require(subject(first)), lambda: self.registry.require(canary),
            lambda: self.see(broken), lambda: self.see(first, origin=canary),
            lambda: member_path(canary + "/../x"), lambda: check_members([canary, canary]),
        ):
            with self.assertRaises(ContractError) as caught:
                call()
            error = caught.exception
            self.assertNotIn(canary, f"{error!r} {error} {error.__dict__} {error.__cause__}")

    def test_repeat_and_second_occurrence(self) -> None:
        record = artifact(b"x")
        self.assertEqual(self.see(record), self.see(record))
        self.see(artifact(b"x", at=T1))
        self.see(record, origin="https://mirror.invalid/x")
        self.assertEqual(len(self.registry.occurrences(subject(record))), 3)
        self.assertEqual(self.registry.ledger.count("source.identity"), 1)

    def test_late_report_does_not_move_a_tag_back(self) -> None:
        tag = {"requested_ref": "stable"}
        old, new = artifact(b"1", revision="r1", at=T1), artifact(b"2", revision="r2", at=T2)
        self.see(new, **tag)
        self.see(old, **tag)
        again = artifact(b"2", revision="r2", at="2030-01-04T00:00:00Z")
        self.assertEqual(self.see(again, **tag)["payload"]["status"], "consistent")

    def test_names_never_identify_an_object(self) -> None:
        self.see(artifact(b"x"), requested_ref="refs/tags/v1")
        for name in ("bundle", "source:\ud800", "source:occurrence:" + "0" * 64, ORIGIN,
                     "refs/tags/v1", "sha256:" + "0" * 64):
            self.refused("not_an_identity", self.registry.require, name)
        self.refused("unknown_identity", self.registry.require, "source:git_blob:" + "0" * 64)
        self.refused("artifact_mismatch", self.registry.require, subject(artifact(b"x")), b"y")

    def test_repository_never_stands_for_bytes(self) -> None:
        repo = repository()
        self.see(repo)
        self.refused("identity_has_no_bytes", self.registry.require, subject(repo), b"")

    def test_parents_must_be_known_and_match(self) -> None:
        repo, outer = repository(), artifact(b"outer")
        blob = git("blob", b"x", repo)
        self.refused("unknown_identity", self.see, blob)
        inner = member(outer, "a/b", b"in")
        self.refused("unknown_identity", self.see, inner)
        self.see(repo)
        self.see(outer)
        self.see(inner)
        self.see(member(inner, "a/b", b"deeper"))
        wrong = identity(
            "archive_member", {"container": subject(outer), "path": "a"}, "sha256:" + "0" * 64, b"in"
        )
        self.refused("container_mismatch", self.see, wrong)
        in_repo = identity(
            "archive_member", {"container": subject(repo), "path": "a"}, "sha256:" + "0" * 64, b"in"
        )
        self.refused("wrong_parent_type", self.see, in_repo)
        commit = git("commit", commit_content(EMPTY_TREE, "one"), repo)
        self.see(commit)
        reached = self.see(blob, within={"identity": subject(commit), "path": "src/x"})
        self.assertIn("within", {item["role"] for item in reached["envelope"]["inputs"]})
        self.refused("ambiguous_path", self.see, blob, within={"identity": subject(commit), "path": "../x"})

    def test_conflict_in_a_container_blocks_its_members(self) -> None:
        outer = artifact(b"outer")
        self.see(outer)
        self.see(artifact(b"replaced", at=T1))
        self.refused("source_conflict", self.see, member(outer, "a", b"in"))

    def test_one_repository_cannot_have_two_owners(self) -> None:
        ours, theirs = repository(), repository("org:beta")
        blob = git("blob", b"x", ours)
        self.see(ours)
        self.see(blob)
        self.see(repository("org:beta", "1002"))
        self.registry.require(subject(blob))
        self.assertEqual(self.see(theirs)["payload"]["status"], "conflicting_metadata")
        for record in (ours, theirs, blob):
            self.refused("source_conflict", self.registry.require, subject(record))

    def test_a_git_object_has_its_repositorys_owner(self) -> None:
        repo = repository()
        self.see(repo)
        real = git("blob", b"x", repo)["payload"]
        other = identity("git_blob", real["locator"], real["revision"], b"x", "org:beta")
        self.refused("owner_mismatch", self.see, other)

    def test_later_conflict_reaches_every_level_below(self) -> None:
        outer = artifact(b"outer")
        inner = member(outer, "a", b"in")
        deepest = member(inner, "b", b"deeper")
        for record in (outer, inner, deepest):
            self.see(record)
        self.registry.require(subject(deepest))
        self.see(artifact(b"replaced", at=T1))
        self.refused("source_conflict", self.registry.require, subject(deepest))

    def test_tag_moved_twice_in_one_second(self) -> None:
        tag = {"requested_ref": "v1"}
        first, second = artifact(b"1", revision="r1"), artifact(b"2", revision="r2")
        self.see(first, **tag)
        self.assertEqual(self.see(second, **tag)["payload"]["status"], "moved_ref")
        later = self.see(artifact(b"2", revision="r2", at=T1), **tag)
        self.assertEqual(later["payload"]["status"], "consistent")


class Paths(ContractTest):
    def test_ambiguous_single_paths(self) -> None:
        for path in (
            "", "/a", "a//b", "a/", "./a", "a/../b", "..", "a\\b", "C:a", "a\x00", "a\nb", "a/b ",
            "a/b.", "e\u0301", "a\u202eb", "a\u200bb", "NUL.txt", "a/com1", "nul .txt", "COM\u00b9", "CONIN$",
            "a\ufe0f", "a\u3164", "a\u034fb", "x" * 1025, "\ud800",
        ):
            with self.subTest(ascii(path)):
                self.refused("ambiguous_path", member_path, path)

    def test_normal_paths_are_unchanged(self) -> None:
        for path in ("a", "a/b.txt", ".hidden/x", "\u00e9/\u6587.md", "with space/x"):
            self.assertEqual(member_path(path), path)

    def test_collisions_between_members(self) -> None:
        for paths in (
            ["a", "a"], ["A", "a"], ["\ufb01", "fi"], ["a", "a/b"], ["Dir/x", "dir/X"],
            ["stra\u00dfe", "STRASSE"],
        ):
            with self.subTest(ascii(paths)):
                self.refused("ambiguous_path", check_members, paths)
        self.assertEqual(check_members(["a/b", "a/c", "d"]), ["a/b", "a/c", "d"])
