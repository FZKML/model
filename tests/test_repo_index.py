"""Repository index: identity, linking, invalidation and rebuild equality (#13)."""

import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from support import ACTOR, NOW, ContractTest

from fzkml_common import seal
from fzkml_common.schema import validate
from repo_index import (
    FactCache,
    GitSource,
    IndexSet,
    ListingSource,
    MemorySource,
    RefTracker,
    across,
    build,
    compare,
    dangling,
    drift,
    explain,
    history,
    pins,
    refresh,
    repository_of,
    selection,
    stale_keys,
    upgrade,
)
from repo_index import python as python_items
from repo_index import rust as rust_items
from repo_index.cfg import evaluate
from repo_index.impact import direct_relationships
from repo_index.text import split_lines

REPO = "example.invalid/synthetic/core"
FILES = {
    "Cargo.toml": '[workspace]\nmembers = ["crates/calc", "crates/bind"]\n',
    "crates/calc/Cargo.toml": '[package]\nname = "calc"\nversion = "0.1.0"\n'
    '[features]\ndefault = []\nfast = []\n[dependencies]\nserde = "=1.0.0"\n',
    "crates/calc/src/lib.rs": """//! Spec: specs/round.md
pub mod round;
pub use round::half_even;

/// Adds one.
pub fn bump(x: i64) -> i64 {
    half_even(x) + 1
}

#[cfg(feature = "fast")]
pub fn quick(x: i64) -> i64 { bump(x) }

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bump_adds_one() { assert_eq!(bump(1), 2); }
}
""",
    "crates/calc/src/round.rs": """pub struct Mode { pub up: bool }
pub trait Rounds { fn apply(&self, x: i64) -> i64; }
impl Rounds for Mode {
    fn apply(&self, x: i64) -> i64 { half_even(x) }
}
pub fn half_even(x: i64) -> i64 { x }
""",
    "crates/bind/Cargo.toml": '[package]\nname = "bind"\n[lib]\nname = "_native"\n'
    '[dependencies]\ncalc = { path = "../calc" }\n',
    "crates/bind/src/lib.rs": """use pyo3::prelude::*;
use calc::bump;
#[pyfunction]
fn bump_py(x: i64) -> i64 { bump(x) }
#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(bump_py, m)?)?;
    Ok(())
}
""",
    "bindings/pyproject.toml": '[project]\nname = "native"\ndependencies = ["demo-lib==1.2"]\n'
    '[tool.maturin]\nmanifest-path = "../crates/bind/Cargo.toml"\n'
    'module-name = "native._native"\n',
    "bindings/python/native/__init__.py": "from ._native import bump_py as bump\n",
    "tests/test_native.py": "from native import bump\n\n\ndef test_bump():\n"
    "    assert bump(1) == 2\n",
    "tests/test_other.py": "def test_nothing():\n    assert True\n",
    "specs/round.md": "# Rounding\n\nImplemented by `half_even` in `crates/calc/src/round.rs`.\n",
    "specs/vectors.json": '{"spec": "specs/round.md"}\n',
    "schemas/a.json": '{"$schema": "s", "$id": "https://x.invalid/a.json", "$defs": {"n": {}}}\n',
    "schemas/b.json": '{"$schema": "s", "$id": "https://x.invalid/b.json", "$ref": "a.json#/$defs/n"}\n',
    "docs/adr/0001-scope.md": "# 1. Scope\n\nStatus: accepted\n\nSee specs/round.md.\n",
    ".github/workflows/ci.yml": "name: ci\non: push\njobs:\n  lint:\n    steps:\n"
    "      - uses: actions/checkout@abc\n  test:\n    needs: [lint]\n    steps:\n"
    "      - run: python tests/test_native.py\n",
    "assets/logo.bin": b"\0\1\2",
    "broken.rs": "fn open( {",
}
BUMP = f"{REPO}#item:calc::bump"
TEST = f"{REPO}#item:tests.test_native.test_bump"
OTHER = f"{REPO}#item:tests.test_other.test_nothing"


def source(changes=None, repo=REPO, drop=()):
    files = {k: v for k, v in {**FILES, **(changes or {})}.items() if k not in drop}
    return MemorySource(repo, files)


def swap(path, old, new):
    assert old in FILES[path]
    return {path: FILES[path].replace(old, new)}


def linked(index, a, b):
    return {(e["kind"], e["confidence"]) for e in index.outgoing(a) if e["target"] == b}


class Identity(ContractTest):
    def test_real_git_objects_match_the_synthetic_source(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {
                **os.environ,
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.invalid",
            }

            def git(*args):
                return subprocess.run(
                    ["git", "-C", folder, *args],
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()

            git("init", "-q")
            for name, body in FILES.items():
                path = Path(folder, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body.encode() if isinstance(body, str) else body)
            git("add", "-A", "-f")
            git("commit", "-qm", "x", "--no-gpg-sign")
            commit = git("rev-parse", "HEAD")
            real = GitSource(REPO, folder, commit)
            self.assertEqual((real.tree, real.entries), (source().tree, source().entries))
            index = build(real)
            a, b = index.document, build(source()).document
            self.assertEqual({**a, "repository": 0}, {**b, "repository": 0})
            find = [sys.executable, "-m", "repo_index", "find",
                    "--repo", REPO, "--git", folder, "--commit", commit, "calc::bump"]
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
            [row] = json.loads(subprocess.check_output([*find, "--relationships"], env=env))
            self.assertEqual(row.pop("relationships"), direct_relationships(index, BUMP))
            self.assertEqual(json.loads(subprocess.check_output(find, env=env)), [row])
            self.refused("moving_reference", GitSource, REPO, folder, "main")
            self.refused("missing_object", GitSource, REPO, folder, "0" * 40)

    def test_truncated_or_substituted_input_is_rejected(self):
        good = source()
        blobs = {e.oid: good.blob(e.oid) for e in good.entries}
        rows = list(good.entries)
        ListingSource(REPO, good.commit, good.tree, rows, blobs)
        self.refused(
            "truncated_tree", ListingSource, REPO, good.commit, good.tree, rows[:-1], blobs
        )
        self.refused(
            "truncated_tree",
            ListingSource,
            REPO,
            good.commit,
            good.tree,
            rows,
            blobs,
            truncated=True,
        )
        blobs[rows[0].oid] = b"other"
        bad = ListingSource(REPO, good.commit, good.tree, rows, blobs)
        self.refused("object_mismatch", build, bad)

    def test_same_names_in_two_repositories_stay_apart(self):
        indexes = IndexSet()
        for repo in (REPO, "example.invalid/synthetic/os"):
            indexes.put(build(source(repo=repo)))
        found = indexes.find("calc::bump")
        self.assertEqual(len({row["symbol"] for row in found}), 2)
        self.assertEqual(len({row["repo"] for row in found}), 2)

    def test_overlay_is_separate_from_main(self):
        indexes = IndexSet()
        indexes.put(build(source()))
        overlay = source(swap("crates/calc/src/lib.rs", "+ 1", "+ 2"))
        indexes.put(build(overlay, scope="pull/7"))
        self.assertEqual(indexes.find("calc::bump")[0]["commit"], source().commit)
        self.assertEqual(indexes.find("calc::bump", "pull/7")[0]["commit"], overlay.commit)
        self.assertEqual(indexes.find("calc::bump", "pull/8"), [])


class Linking(ContractTest):
    def setUp(self):
        self.index = build(source())

    def test_direct_relationships_cite_both_ends(self):
        half = f"{REPO}#item:calc::round::half_even"
        report = direct_relationships(self.index, BUMP)
        edge = {"source": self.index.citation(BUMP), "target": self.index.citation(half),
                "kind": "references", "confidence": "resolved"}
        self.assertIn(edge, report["outgoing"])
        self.assertIn(edge, direct_relationships(self.index, half)["incoming"])
        self.assertTrue(all(row["kind"] != "contains" for rows in report.values() for row in rows))

    def test_direct_relationships_bound_to_revision_selection_and_repository(self):
        quick = f"{REPO}#item:calc::quick"
        fast = build(source(), selection({"calc": ["fast"]}))
        [reference] = [row for row in direct_relationships(fast, BUMP)["incoming"]
                       if row["source"]["symbol"] == quick]
        self.assertEqual(reference["source"]["active"], "active")
        self.assertEqual(reference["target"]["index"], fast.digest)
        self.assertNotEqual(reference["target"]["index"], self.index.digest)
        renamed = build(source(swap("crates/calc/src/lib.rs", "fn bump(", "fn advance("),
                               drop=("crates/calc/src/round.rs",)))
        self.refused("symbol_not_found", direct_relationships, renamed, BUMP)
        [new] = renamed.find("advance")
        self.assertNotIn("crates/calc/src/round.rs", {
            row["target"]["path"] for row in direct_relationships(renamed, new["key"])["outgoing"]
        })
        other = build(source(repo="example.invalid/synthetic/other"))
        self.refused("symbol_not_found", direct_relationships, other, BUMP)
        [same_name] = other.find("calc::bump")
        report = direct_relationships(other, same_name["key"])
        self.assertTrue(report["outgoing"])
        for row in report["outgoing"]:
            self.assertEqual(row["target"]["repo"], "example.invalid/synthetic/other")

    def test_rust_paths_reexports_and_traits(self):
        half = f"{REPO}#item:calc::round::half_even"
        self.assertEqual(linked(self.index, BUMP, half), {("references", "resolved")})
        self.assertIn("calc::half_even", self.index.symbols[half]["aliases"])
        impl = next(k for k in self.index.symbols if "#impl:" in k)
        self.assertTrue(linked(self.index, impl, f"{REPO}#item:calc::round::Rounds"))
        self.assertTrue(linked(self.index, impl, f"{REPO}#item:calc::round::Mode"))

    def test_test_reaches_rust_through_the_binding(self):
        self.assertIn(TEST, self.index.tests_for(BUMP))
        self.assertNotIn(OTHER, self.index.tests_for(BUMP))
        binding = f"{REPO}#binding:native._native.bump_py"
        self.assertTrue(linked(self.index, binding, f"{REPO}#item:_native::bump_py"))

    def test_documents_schemas_workflows_and_dependencies(self):
        section = f"{REPO}#section:specs/round.md#Rounding"
        self.assertTrue(linked(self.index, section, f"{REPO}#item:calc::round::half_even"))
        self.assertTrue(linked(self.index, section, f"{REPO}#file:crates/calc/src/round.rs"))
        self.assertEqual(self.index.symbols[f"{REPO}#doc:docs/adr/0001-scope.md"]["kind"], "adr")
        self.assertEqual(self.index.symbols[f"{REPO}#doc:specs/round.md"]["kind"], "specification")
        self.assertTrue(
            linked(self.index, f"{REPO}#doc:schemas/b.json", f"{REPO}#def:schemas/a.json#/$defs/n")
        )
        job = f"{REPO}#job:.github/workflows/ci.yml#test"
        self.assertTrue(linked(self.index, job, f"{REPO}#file:tests/test_native.py"))
        self.assertTrue(linked(self.index, job, f"{REPO}#job:.github/workflows/ci.yml#lint"))
        systems = {
            (d["system"], d["name"], d["version"]) for d in self.index.document["dependencies"]
        }
        self.assertLessEqual(
            {
                ("cargo", "serde", "=1.0.0"),
                ("pypi", "demo-lib", "==1.2"),
                ("action", "actions/checkout", "abc"),
            },
            systems,
        )

    def test_every_file_is_indexed_or_in_the_skip_ledger(self):
        skipped = {s["path"]: s["reason"] for s in self.index.document["skipped"]}
        self.assertEqual(skipped["assets/logo.bin"], "binary")
        self.assertTrue(skipped["broken.rs"].startswith("parse-error"))
        rows = self.index.document["coverage"]
        self.assertEqual(sum(r["indexed"] + r["skipped"] for r in rows), len(FILES))

    def test_features_decide_activation(self):
        quick = f"{REPO}#item:calc::quick"
        self.assertEqual(self.index.symbols[quick]["active"], "inactive")
        fast = build(source(), selection({"calc": ["fast"]}))
        self.assertEqual(fast.symbols[quick]["active"], "active")
        self.assertEqual(
            self.index.symbols[f"{REPO}#item:calc::tests::bump_adds_one"]["active"], "unknown"
        )

    def test_documents_match_the_schema_and_seal(self):
        validate(self.index.document, "symbol/document-1.1.0.json")
        repo = self.index.document["repository"]
        record = seal(
            kind="symbol.index",
            subject_id=f"index:{repo['id']}@{repo['commit']}",
            payload=self.index.manifest(),
            purpose="indexing",
            actor=ACTOR,
            policy_epoch=0,
            created_at=NOW,
        )
        self.assertEqual(record["payload"]["document"], self.index.digest)


class Refresh(ContractTest):
    def move(self, changes=None, drop=(), chosen=None):
        """Refresh from the base repository and require equality with a clean build."""
        cache = FactCache()
        base = build(source(), cache=cache)
        after = source(changes, drop=drop)
        result = refresh(base, after, cache, chosen)
        clean = build(after, chosen)
        self.assertEqual(result.index.document, clean.document)
        self.assertEqual(result.index.digest, clean.digest)
        return result

    def test_rust_rename_reaches_binding_and_test(self):
        changes = {p: FILES[p].replace("bump_py", "raise_py") for p in ("crates/bind/src/lib.rs",)}
        result = self.move(changes)
        self.assertEqual(result.extracted, ("crates/bind/src/lib.rs",))
        stale = stale_keys(result.changes)
        self.assertIn(f"{REPO}#binding:native._native.bump_py", result.changes["deleted"])
        self.assertIn(TEST, stale)
        self.assertNotIn(OTHER, stale)
        self.assertIn(
            {
                "from": f"{REPO}#item:_native::bump_py",
                "to": f"{REPO}#item:_native::raise_py",
                "unique": True,
            },
            result.changes["rename_candidates"],
        )

    def test_changed_body_reaches_callers_across_languages(self):
        result = self.move(swap("crates/calc/src/round.rs", "i64 { x }", "i64 { x & !1 }"))
        for key in (BUMP, TEST, f"{REPO}#section:specs/round.md#Rounding"):
            self.assertIn(key, result.changes["invalidated"])
        self.assertNotIn(OTHER, stale_keys(result.changes))

    def test_deleted_symbol_invalidates_users(self):
        result = self.move(drop=("crates/calc/src/round.rs",))
        self.assertIn(f"{REPO}#item:calc::round::half_even", result.changes["deleted"])
        self.assertIn(TEST, stale_keys(result.changes))

    def test_feature_change_without_any_file_change(self):
        result = self.move(chosen=selection({"calc": ["fast"]}))
        self.assertEqual(result.extracted, ())
        self.assertEqual(result.changes["activation_changed"], [f"{REPO}#item:calc::quick"])

    def test_activation_change_invalidates_callers(self):
        files = {
            "Cargo.toml": '[package]\nname = "a"\n[features]\nfast = []\n',
            "src/lib.rs": 'mod k { #[cfg(feature = "fast")] pub fn q() {} }\n'
            "pub mod prelude { pub use crate::k::*; }\n"
            "fn user() { crate::prelude::q() }\nfn idle() {}\n",
        }
        cache, tree = FactCache(), MemorySource(REPO, files)
        base = build(tree, cache=cache)
        changes = refresh(base, tree, cache, selection({"a": ["fast"]})).changes
        self.assertEqual(changes["activation_changed"], [f"{REPO}#item:a::k::q"])
        self.assertIn(f"{REPO}#item:a::user", changes["invalidated"])
        self.assertNotIn(f"{REPO}#item:a::idle", stale_keys(changes))

    def test_specification_change_reaches_everything_that_cites_it(self):
        result = self.move(swap("specs/round.md", "Rounding\n", "Rounding\n\nTies go up.\n"))
        stale = stale_keys(result.changes)
        self.assertIn(f"{REPO}#doc:specs/vectors.json", stale)
        self.assertIn(f"{REPO}#doc:docs/adr/0001-scope.md", stale)

    def test_comment_moves_lines_without_changing_meaning(self):
        result = self.move(
            swap("crates/calc/src/lib.rs", "/// Adds one.\n", "/// Adds\n/// one.\n")
        )
        self.assertIn(BUMP, result.changes["relocated"])
        self.assertNotIn(BUMP, result.changes["changed"])
        self.assertIn(BUMP, stale_keys(result.changes))  # the cited blob is gone

    def test_random_edit_sequences_equal_clean_rebuilds(self):
        choose = random.Random(13)
        cache, files = FactCache(), dict(FILES)
        index = build(MemorySource(REPO, files), cache=cache)
        for step in range(40):
            path = choose.choice(sorted(files))
            action = choose.choice(("edit", "delete", "move", "restore"))
            if action == "edit" and isinstance(files[path], str):
                lines = files[path].splitlines(keepends=True)
                choose.shuffle(lines) if step % 7 == 0 else lines.pop(choose.randrange(len(lines)))
                files[path] = "".join(lines) or "\n"
            elif action == "delete" and len(files) > 5:
                del files[path]
            elif action == "move":
                files[f"moved{step}/{path}"] = files.pop(path)
            else:
                files.update({k: v for k, v in FILES.items() if k == choose.choice(sorted(FILES))})
            after = MemorySource(REPO, files)
            index = refresh(index, after, cache).index
            self.assertEqual(index.digest, build(after).digest, step)

    def test_no_change_reports_nothing(self):
        changes = compare(build(source()), build(source()))
        self.assertEqual(stale_keys(changes), set())

    def test_force_push_is_visible(self):
        refs = RefTracker()
        self.assertEqual(refs.observe(REPO, "main", "a", set()), "created")
        self.assertEqual(refs.observe(REPO, "main", "b", {"a"}), "advanced")
        self.assertEqual(refs.observe(REPO, "main", "c", {"a"}), "force-pushed")
        self.assertFalse(refs.is_current(REPO, "main", "b"))


def changes(files, edits):
    cache = FactCache()
    base = build(MemorySource(REPO, files), cache=cache)
    after = MemorySource(REPO, {**files, **edits})
    result = refresh(base, after, cache)
    assert result.index.document == build(after).document
    return result.changes


class Impact(ContractTest):
    """Renamed, moved, removed and changed symbols, each with the reason a test is affected."""

    HALF = f"{REPO}#item:calc::round::half_even"

    def report(self, edits=None, drop=()):
        old, new = build(source()), build(source(edits, drop=drop))
        found = explain(old, new)
        reached = {row["symbol"]: row for rows in found["affected"].values() for row in rows}
        graphs = {(e["source"], e["target"], e["kind"], e["confidence"])
                  for index in (old, new) for e in index.document["edges"]}
        for row in reached.values():  # Every step is a real edge and the chain is connected.
            at = row["symbol"]
            for step in row["chain"]:
                self.assertEqual(step["source"], at)
                self.assertIn(tuple(step[k] for k in ("source", "target", "kind", "confidence")), graphs)
                at = step["target"]
            self.assertEqual(at, row["cause"])
        return found, reached, {row["symbol"]: row for row in found["changes"]}

    def test_changed_body_is_not_an_interface_change(self):
        _, reached, seeds = self.report(swap("crates/calc/src/round.rs", "i64 { x }", "i64 { x & !1 }"))
        self.assertEqual((seeds[self.HALF]["change"], seeds[self.HALF]["interface"]), ("changed", False))
        row = reached[TEST]
        self.assertEqual((row["cause"], row["confidence"], row["asserts"]), (self.HALF, "resolved", True))
        self.assertIn("binds", {step["kind"] for step in row["chain"]})
        self.assertIn(TEST, seeds[self.HALF]["reached_by"])
        self.assertNotIn(OTHER, reached)

    def test_changed_signature_is_an_interface_change(self):
        _, _, seeds = self.report(swap("crates/calc/src/round.rs", "fn half_even(x: i64)", "fn half_even(x: i32)"))
        self.assertTrue(seeds[self.HALF]["interface"])
        python = {"tests/test_native.py": FILES["tests/test_native.py"] + "\n\ndef used(a):\n    return a\n"}
        more = {"tests/test_native.py": python["tests/test_native.py"].replace("used(a)", "used(a, b=1)")}
        found = compare(build(source(python)), build(source(more)))
        self.assertEqual(found["interface_changed"], [])  # Test helpers are not an interface.

    def test_removed_and_renamed(self):
        edits = {path: str(FILES[path]).replace("half_even", "ties_even")
                 for path in ("crates/calc/src/round.rs", "crates/calc/src/lib.rs")}
        _, reached, seeds = self.report(edits)
        gone = seeds[self.HALF]
        self.assertEqual((gone["change"], gone["interface"]), ("deleted", True))
        self.assertEqual(gone["renamed_to"], f"{REPO}#item:calc::round::ties_even")
        self.assertIn(TEST, reached)

    def test_moved_to_another_module(self):
        body = "pub fn half_even(x: i64) -> i64 { x }\n"
        edits = swap("crates/calc/src/round.rs", body, "use crate::other::half_even;\n")
        edits["crates/calc/src/other.rs"] = body
        edits["crates/calc/src/lib.rs"] = FILES["crates/calc/src/lib.rs"].replace(
            "pub use round", "pub mod other;\npub use other")
        _, reached, seeds = self.report(edits)
        self.assertEqual(seeds[self.HALF]["renamed_to"], f"{REPO}#item:calc::other::half_even")
        self.assertIn(TEST, reached)

    def test_specification_change_names_the_citing_documents(self):
        found, reached, _ = self.report(swap("specs/round.md", "Rounding\n", "Rounding\n\nTies go up.\n"))
        self.assertIn(f"{REPO}#doc:specs/vectors.json", reached)
        self.assertEqual({row["symbol"] for row in found["affected"]["tests"]}, set())

    def test_one_schema_definition(self):
        a = ('{"$schema": "s", "$id": "https://x.invalid/a.json", "$defs": '
             '{"n": {"type": "%s"}, "m": {"$ref": "#/$defs/n"}, "x/y": {}}}\n')
        c = '{"$schema": "s", "$id": "https://x.invalid/c.json", "$ref": "https://x.invalid/a.json#/$defs/x~1y"}\n'
        base = {"schemas/a.json": a % "string", "schemas/c.json": c}
        old = build(source(base))
        name = f"{REPO}#def:schemas/a.json#/$defs/"
        self.assertTrue(linked(old, f"{REPO}#doc:schemas/c.json", name + "x/y"))
        found = explain(old, build(source({**base, "schemas/a.json": a % "integer"})))
        rows = {row["symbol"]: row for row in found["changes"]}
        self.assertTrue(rows[name + "n"]["interface"])
        self.assertEqual(rows[name + "n"]["reached_by"], [name + "m", f"{REPO}#doc:schemas/b.json"])
        self.assertNotIn(name + "x/y", rows)
        self.assertEqual(compare(old, build(source({**base, "schemas/a.json": (a % "string").replace(", ", ",\n")})))
                         ["interface_changed"], [])  # Layout only.
        self.assertNotIn(f"{REPO}#doc:schemas/c.json", {r["symbol"] for r in found["affected"]["documents"]})

    def test_a_guess_is_never_presented_as_resolved(self):
        edits = swap("crates/calc/src/round.rs", "i64 { half_even(x) }", "i64 { half_even(x) + 0 }")
        edits["tests/test_other.py"] = "def test_nothing(thing):\n    assert thing.apply(1)\n"
        old = build(source({"tests/test_other.py": edits["tests/test_other.py"]}))
        found = explain(old, build(source(edits)))
        rows = {row["symbol"]: row for row in found["affected"]["tests"]}
        self.assertEqual(rows[OTHER]["confidence"], "name-only")
        guesses = [row for row in direct_relationships(old, OTHER)["outgoing"]
                   if row["target"]["symbol"].endswith("::apply")]
        self.assertTrue(guesses)
        self.assertEqual({row["confidence"] for row in guesses}, {"name-only"})

    def test_reaches_exactly_what_the_comparison_invalidates(self):
        choose, files = random.Random(7), dict(FILES)
        for _ in range(25):
            path = choose.choice([p for p in sorted(files) if isinstance(files[p], str)])
            after, lines = dict(files), files[path].splitlines(keepends=True)
            lines.pop(choose.randrange(len(lines)))
            after[path] = "".join(lines) or "\n"
            old, new = build(MemorySource(REPO, files)), build(MemorySource(REPO, after))
            changes = compare(old, new)
            rows = [row for group in explain(old, new)["affected"].values() for row in group]
            known = {row["symbol"] for row in rows}
            self.assertLessEqual({*changes["invalidated"], *changes["possibly_invalidated"]}, known)
            files = after

    def test_public_symbol_that_no_test_names(self):
        edits = {"crates/calc/src/round.rs": FILES["crates/calc/src/round.rs"]
                 + "pub fn lonely() {}\npub(crate) fn inner() {}\nfn hidden() {}\n"}
        found, _, _ = self.report(edits)
        self.assertEqual(found["untested"], [f"{REPO}#item:calc::round::lonely"])


class Assertions(ContractTest):
    def test_python(self):
        def asserts(body):
            text = "class T:\n    def test_x(self):\n" + "".join(f"        {line}\n" for line in body)
            return python_items.extract(text)["items"][-1]["asserts"]

        self.assertIn("f", asserts(["assert f(1) == 2"]))
        self.assertIn("f", asserts(["self.assertEqual(f(1), 2)"]))
        self.assertIn("f", asserts(["with self.assertRaises(ValueError):", "    f(1)"]))
        self.assertIn("f", asserts(["with pytest.raises(ValueError):", "    f(1)"]))
        self.assertIn("f", asserts(["a, b = f(1)", "c = b + 1", "assert c"]))
        self.assertIn("f", asserts(["self.assertTrue(expr=f())"]))
        self.assertNotIn("f", asserts(["f(1)", "assert True"]))
        self.assertNotIn("f", asserts(["a = f(1)", "b = 2", "assert b"]))
        self.assertEqual(asserts(["x = x + 1", "assert x"]), ["x"])  # terminates

    def test_rust(self):
        def asserts(body):
            return rust_items.extract(f"#[test] fn t() {{ {body} }}")["items"][0]["asserts"]

        self.assertIn("f", asserts("assert_eq!(f(1), 2);"))
        self.assertIn("f", asserts("let (a, mut b) = f(1); let c = b; assert!(c > 0, \"m\");"))
        self.assertIn("f", asserts("debug_assert!(f());"))
        self.assertNotIn("f", asserts("f(1); assert!(true);"))
        self.assertNotIn("f", asserts("let a = f(1); assert!(g());"))
        self.assertEqual(rust_items.extract("fn t() { assert }")["items"][0]["asserts"], [])

    def test_only_tests_assert(self):
        index = build(source())
        self.assertIn(TEST, index.asserted_in(f"{REPO}#binding:native._native.bump_py"))
        self.assertIn(f"{REPO}#item:calc::tests::bump_adds_one", index.asserted_in(BUMP))
        self.assertNotIn(TEST, index.asserted_in(BUMP))  # Only through the binding.
        self.assertIn(TEST, index.tests_for(BUMP))


class Drift(ContractTest):
    def test_text_left_behind(self):
        before = {"specs/other.md": "# Other\n\nSee `bump_adds_one`.\n"}
        old = build(source(before))
        section = f"{REPO}#section:specs/round.md#Rounding"
        for edits, status in (
            (swap("crates/calc/src/round.rs", "i64 { x }", "i64 { x & !1 }"), "body"),
            (swap("crates/calc/src/round.rs", "fn half_even(x: i64)", "fn half_even(x: i32)"), "interface"),
            ({p: str(FILES[p]).replace("half_even", "ties_even")
              for p in ("crates/calc/src/round.rs", "crates/calc/src/lib.rs")}, "gone"),
        ):
            rows = drift(old, build(source({**before, **edits})))
            self.assertEqual([(r["section"], r["status"]) for r in rows], [(section, status)])
        self.assertEqual(rows[0]["renamed_to"], f"{REPO}#item:calc::round::ties_even")
        self.assertEqual(drift(old, old), [])

    def test_text_edited_with_the_code_is_not_reported(self):
        edits = {p: str(FILES[p]).replace("half_even", "ties_even")
                 for p in ("crates/calc/src/round.rs", "crates/calc/src/lib.rs", "specs/round.md")}
        self.assertEqual(drift(build(source()), build(source(edits))), [])

    def test_missing_paths(self):
        text = ("# A\n`crates/calc/src/gone.rs` `src/round.rs` `crates/calc/src/round.rs:3`\n"
                "`specs/round.md` `target/x.rs` `https://x.invalid/a.md` crates/plain.rs `crates/calc`\n")
        rows = dangling(source({"docs/a.md": text, "src/one.txt": "x\n", "docs/bad.md": b"\xff"}))
        self.assertEqual([(r["path"], r["line"], r["names"], r["elsewhere"]) for r in rows], [
            ("docs/a.md", 2, "crates/calc/src/gone.rs", []),
            ("docs/a.md", 2, "src/round.rs", ["crates/calc/src/round.rs"]),
        ])


class History(ContractTest):
    def test_a_symbol_through_commits(self):
        def at(text, path="src/lib.rs"):
            return build(MemorySource(REPO, {"Cargo.toml": '[package]\nname = "a"\n', path: text}))

        steps = [at("fn z() {}"), at("fn z() {}\npub fn f() { 1 }"), at("\nfn z() {}\npub fn f() { 1 }"),
                 at("fn z() {}\npub fn f() { 2 }"), at("fn z() {}\npub fn f(a: u8) { 2 }"),
                 at("fn z() {}\npub fn g(a: u8) { 2 }"), at("fn z() {}"), at("pub fn f() {}")]
        rows = history(steps, "a::f")
        self.assertEqual([row["event"] for row in rows], [
            "added", "changed", "interface_changed", "renamed", "deleted", "added"])
        self.assertEqual(rows[3]["symbol"], f"{REPO}#item:a::g")
        self.assertEqual(rows[1]["commit"], steps[3].document["repository"]["commit"])
        self.assertEqual(history(steps[:1], "missing"), [])
        self.refused("no_commits", history, [], "f")
        self.refused("ambiguous_symbol", history, [at("mod x { pub fn f() {} } mod y { pub fn f() {} }")], "f")


class OutsideNames(ContractTest):
    """A dependency has no symbol here, so swapping one must show on the item that uses it."""

    def check_swap(self, files, path, old, new, name, caller, untouched):
        self.assertIn(old, files[path])
        found = changes(files, {path: files[path].replace(old, new)})
        self.assertIn(f"{REPO}#item:{name}", found["rebound"])
        self.assertIn(f"{REPO}#item:{caller}", found["invalidated"])
        self.assertNotIn(f"{REPO}#item:{untouched}", found["rebound"] + found["invalidated"])

    def test_python(self):
        user = "from a import total\n\ndef use():\n    return total()\n"
        body = "\n\ndef total():\n    return Number(1)\n\ndef idle():\n    return 2\n"
        for old, new in (
            ("from decimal import Decimal as Number", "from other import Float as Number"),
            ("import decimal as Number", "import other as Number"),
            ("from decimal import *", "from other import *"),
            (
                "try:\n    from fast import Number\nexcept ImportError:\n    from slow import Number",
                "try:\n    from quick import Number\nexcept ImportError:\n    from slow import Number",
            ),
        ):
            files = {"a.py": old + body, "b.py": user, "slow.py": "def Number(x):\n    return x\n"}
            with self.subTest(old):
                self.check_swap(files, "a.py", old, new, "a.total", "b.use", "a.idle")

    def test_python_through_a_module_that_passes_it_on(self):
        files = {
            "names.py": "from decimal import Decimal as Number\n",
            "a.py": "from names import Number\n\ndef total():\n    return Number(1)\n\ndef idle():\n    pass\n",
            "b.py": "from a import total\n\ndef use():\n    return total()\n",
        }
        self.check_swap(files, "names.py", "decimal", "other", "a.total", "b.use", "a.idle")

    def test_rust(self):
        body = "\npub fn total() { H::new(); }\npub fn idle() {}\npub fn user() { total() }\n"
        for old, new in (
            ("use std::collections::HashMap as H;", "use std::collections::BTreeMap as H;"),
            ("use fast::*;", "use slow::*;"),
            ("mod p { pub use fast::H; }\nuse p::H;", "mod p { pub use slow::H; }\nuse p::H;"),
            ("mod p { pub use fast::H; }\nuse p::*;", "mod p { pub use slow::H; }\nuse p::*;"),
        ):
            files = {"Cargo.toml": '[package]\nname = "a"\n', "src/lib.rs": old + body}
            if "*" in old and "mod" not in old:  # Any unknown name may come from a glob.
                files["src/lib.rs"] = files["src/lib.rs"].replace("total() }", "crate::total() }")
            with self.subTest(old):
                self.check_swap(files, "src/lib.rs", old, new, "a::total", "a::user", "a::idle")

    def test_rust_impl_of_an_outside_trait(self):
        files = {
            "Cargo.toml": '[package]\nname = "a"\n',
            "src/lib.rs": "use fast::Hash as H;\npub struct S;\nimpl H for S { fn go(&self) {} }\n",
        }
        found = changes(files, {"src/lib.rs": files["src/lib.rs"].replace("fast", "slow")})
        self.assertTrue(any("#impl:" in key for key in found["rebound"]), found["rebound"])


class Lines(ContractTest):
    ODD = "\f\v\x1c\u0085\u2028"

    def test_only_a_newline_ends_a_line(self):
        self.assertEqual(split_lines(f"a{self.ODD}\r\nb\n\nc"), [f"a{self.ODD}", "b", "", "c"])
        self.assertEqual((split_lines(""), split_lines("\n"), split_lines("a\n")), ([], [""], ["a"]))

    def test_change_below_odd_separators_is_seen(self):
        old = f"# x\f\f\nNOTE = '{self.ODD[3:]}'\n\ndef val():\n    return 1\n"
        files = {"a.py": old, "b.py": "from a import val\n\ndef use():\n    return val()\n"}
        found = changes(files, {"a.py": old.replace("return 1", "return 2")})
        self.assertIn(f"{REPO}#item:a.val", found["changed"])
        self.assertIn(f"{REPO}#item:b.use", found["invalidated"])

    def test_sections_and_jobs_use_the_same_lines(self):
        text = f"# One\n{self.ODD}\n# Two\nbody\n"
        index = build(MemorySource(REPO, {"a.md": text}))
        self.assertEqual(index.symbols[f"{REPO}#section:a.md#Two"]["span"], [3, 4])
        flow = f"# {self.ODD}\njobs:\n  one:\n    steps: []\n"
        index = build(MemorySource(REPO, {".github/workflows/a.yml": flow}))
        self.assertEqual(index.symbols[f"{REPO}#job:.github/workflows/a.yml#one"]["span"], [3, 4])

    def test_no_span_ends_after_the_last_line(self):
        files = {
            "a.json": '{\n  "k": 1\n}\n', "b.txt": "one\ntwo", "c.toml": "x = 1\n", "d.py": "x = 1\n",
            "e.md": "# One\nbody\n", "src/lib.rs": "pub fn f() {}\n", "Cargo.toml": '[package]\nname = "z"\n',
            "s.json": '{\n  "$schema": "x",\n  "$id": "a",\n  "$defs": {"d": {}}\n}\n',
            ".github/workflows/a.yml": "jobs:\n  one:\n    steps: []\n",
        }
        index = build(MemorySource(REPO, files))
        seen = set()
        for key, symbol in index.symbols.items():
            with self.subTest(key):
                first, last = symbol["span"]
                self.assertLessEqual((1, first), (first, last))
                self.assertLessEqual(last, len(split_lines(files[symbol["path"]])))
                seen.add(symbol["path"])
        self.assertLessEqual({"a.json", "b.txt", "s.json", "d.py", "e.md", "src/lib.rs"}, seen)

    def test_lone_carriage_return_is_a_gap(self):
        index = build(MemorySource(REPO, {"a.py": "x = 1\ry = 2\n"}))
        self.assertIn("lone carriage return", index.document["skipped"][0]["reason"])


class Hostile(ContractTest):
    """One bad file is one gap. The rest of the index must still be built."""

    def test_wrong_types(self):
        cargo = '[package]\nname = "z"\n'
        cases = [("Cargo.toml", '[package]\nname = 5\n'), ("z.json", '{"$schema": "x", "$id": [1]}'),
                 ("z.json", '{"$schema": "x", "$id": "\\ud800"}'), ("z.json", '{"$schema": "x", "$id": "a", "$defs": [1]}'),
                 ("pyproject.toml", "[tool.maturin]\nmanifest-path = 1\n")]
        cases += [("Cargo.toml", cargo + more) for more in (
            '[dependencies]\nfoo = ["abc"]\n', "[dependencies]\nfoo = 1\n", "[lib]\npath = 5\n",
            "[lib]\nname = 5\n", "[features]\na = [1]\n", '[features]\na = "b"\n', "[workspace]\nmembers = 1\n",
            *(f"[dependencies]\nfoo = {{ {field} = {value} }}\n" for field, value in (
                ("path", 1), ("git", 1), ("rev", "[1]"), ("version", 1), ("package", 1), ("features", 1),
                ("optional", '"x"'), ("workspace", 1), ("default-features", 1))),
        )]
        cases += [("Cargo.lock", f"[[package]]\n{field} = 1\n") for field in ("name", "version", "source", "checksum")]
        for path, text in cases:
            with self.subTest(path=path, text=text):
                index = build(MemorySource(REPO, {path: text, "ok.py": "def fine(): pass\n"}))
                self.assertEqual([row["path"] for row in index.document["skipped"]], [path])
                self.assertIn(f"{REPO}#item:ok.fine", index.symbols)

    def test_very_long_number(self):
        def digests(tail):
            text = f"def big():\n    return 0x{'f' * 5000}{tail}\n"
            index = build(MemorySource(REPO, {"a.py": text}))
            self.assertEqual(index.document["skipped"], [])
            return index.symbols[f"{REPO}#item:a.big"]["shape"]

        self.assertNotEqual(digests("1"), digests("2"))


class Parsing(ContractTest):
    def names(self, text):
        return [(i["kind"], i["name"]) for i in rust_items.extract(text)["items"]]

    def test_rust_text_that_looks_like_items(self):
        text = """// fn a() {}
/* fn b() { /* nested */ } */
const S: &str = r#"fn c() {} "quoted" "#;
fn real<'a>(x: &'a str, c: char) -> bool { c == '{' && x == "}" && b'\\'' == 39 }
unsafe extern "C" { fn foreign(); }
impl<T: Fn() -> u8> Holder<T> where T: for<'b> Tr<'b> { const fn m(&self) {} }
"""
        self.assertEqual(
            self.names(text),
            [
                ("const", "S"),
                ("fn", "real"),
                ("fn", "foreign"),
                ("impl", "impl<T:Fn()->u8>Holder<T>"),
                ("fn", "m"),
            ],
        )

    def test_recursive_imports_terminate(self):
        files = {
            "Cargo.toml": '[package]\nname = "a"\n',
            "src/lib.rs": "mod x; mod y; use alloc::alloc; use ext::*;\nfn f() { g(); alloc(); }",
            "src/x.rs": "pub use crate::y::*; pub use crate::y::q::p;",
            "src/y.rs": "pub use crate::x::*; pub use crate::x::p::q; fn g() { h() }",
        }
        self.assertTrue(build(MemorySource(REPO, files)).find("a::f"))

    def test_python_is_parsed_and_never_run(self):
        found = python_items.extract("raise SystemExit('ran')\n\ndef f(): pass\n")
        self.assertEqual([i["name"] for i in found["items"]], ["f"])
        hostile = MemorySource(
            REPO,
            {
                "a.py": "(" * 5000,
                "b.rs": "mod a{" * 5000 + "}" * 5000,
                "c.json": "[" * 200000,
                "d.json": '{"a":1,"a":2}',
            },
        )
        self.assertEqual(len(build(hostile).document["skipped"]), 4)

    def test_cfg_is_three_valued(self):
        on = frozenset({"a"})
        for text, expected in (
            ('feature="a"', True),
            ('not(feature="a")', False),
            ("test", None),
            ('all(feature="b",test)', False),
            ('any(feature="a",test)', True),
            ('all(feature="a",test)', None),
            ("not(test)", None),
        ):
            self.assertIs(evaluate(text, on, {}), expected, text)
        self.assertIs(evaluate('target_os="none"', on, {"target_os": "none"}), True)


class Across(ContractTest):
    """An invented system that uses the invented core at one exact commit."""

    USER = "example.invalid/synthetic/system"
    CALC = "crates/calc/src/lib.rs"

    def system(self, pin=None, code=None, line=None, **files):
        pin = pin or f'rev = "{source().commit}"'
        line = line or f'calc = {{ git = "https://{REPO}.git", {pin} }}'
        code = code or (
            "use calc::bump;\n"
            "pub fn frames(x: i64) -> i64 { bump(x) }\n"
            "pub fn twice(x: i64) -> i64 { frames(x) * 2 }\n"
            "pub fn up() -> calc::round::Mode { calc::round::Mode { up: true } }\n"
            "pub fn even(x: i64) -> i64 { calc::half_even(x) }\n"
            "pub fn bare(x: i64) -> i64 { x }\n"
        )
        cargo = f'[package]\nname = "sys"\n[dependencies]\n{line}\n'
        return build(MemorySource(self.USER, {"Cargo.toml": cargo, "src/lib.rs": code} | files))

    def uses(self, found):
        return {(u["source"].split("#item:")[1], u["target"].split("#item:")[1]) for u in found["uses"]}

    def test_exact_pin(self):
        found = across([build(source()), self.system()])
        self.assertEqual(self.uses(found), {
            ("sys::frames", "calc::bump"), ("sys::up", "calc::round::Mode"), ("sys::even", "calc::round::half_even")})
        self.assertEqual({u["confidence"] for u in found["uses"]}, {"resolved"})
        self.assertEqual(([p["state"] for p in found["pins"]], found["gaps"]), (["pinned_here"], []))
        self.assertEqual(across([self.system(), build(source())]), found)

    def test_same_name_in_both(self):
        """A local item of the same name is not the other repository's."""
        code = "pub fn bump(x: i64) -> i64 { x }\npub fn frames(x: i64) -> i64 { bump(x) }\n"
        found = across([build(source()), self.system(code=code)])
        self.assertEqual((found["uses"], found["gaps"]), ([], []))

    def test_pin_states(self):
        commit = source().commit
        lock = '[[package]]\nname = "calc"\nversion = "0.1.0"\nsource = "git+https://%s.git?branch=main#%s"\n'
        for state, pin, locked in (
            ("pinned_elsewhere", 'rev = "' + "a" * 40 + '"', None),
            ("not_pinned", 'branch = "main"', None),
            ("not_pinned", f'rev = "{commit[:12]}"', None),
            ("pinned_here", 'branch = "main"', commit),
            ("pinned_elsewhere", 'branch = "main"', "b" * 40),
            ("pins_disagree", f'rev = "{commit}"', "b" * 40),
            ("not_pinned", 'branch = "main"', "main"),
        ):
            with self.subTest(pin=pin, locked=locked):
                files = {"Cargo.lock": lock % (REPO, locked)} if locked else {}
                index = self.system(pin, **files)
                [row] = pins([build(source()), index])
                self.assertEqual(row["state"], state)
                found = across([build(source()), index])
                self.assertEqual(bool(found["uses"]), state == "pinned_here")
                if state != "pinned_here":
                    self.assertEqual({gap["reason"] for gap in found["gaps"]}, {state})
        # Another repository with the same package name settles nothing.
        index = self.system('branch = "main"', **{"Cargo.lock": lock % ("example.invalid/other/core", commit)})
        self.assertEqual(pins([build(source()), index])[0]["state"], "not_pinned")

    def test_renamed_dependency_and_library(self):
        line = f'maths = {{ package = "calc", git = "https://{REPO}", rev = "{source().commit}" }}'
        found = across([build(source()), self.system(line=line, code="pub fn f() { maths::bump(1); calc::bump(1); }\n")])
        self.assertEqual({u["name"] for u in found["uses"]}, {"maths::bump"})
        line = f'bind = {{ git = "https://{REPO}", rev = "{source().commit}" }}'
        found = across([build(source()), self.system(line=line, code="pub fn f() { _native::bump_py(1); }\n")])
        self.assertEqual(self.uses(found), {("sys::f", "_native::bump_py")})

    def test_what_cannot_be_seen_is_a_gap(self):
        found = across([build(source()), self.system(code="pub fn f() { calc::made_by_a_macro(1); }\n")])
        self.assertEqual([(g["name"], g["reason"]) for g in found["gaps"]], [("calc::made_by_a_macro", "not_found")])
        self.assertEqual(found["uses"], [])

    def test_member_leads_to_its_type(self):
        found = across([build(source()), self.system(code="pub fn f() { calc::round::Mode::unlisted(); }\n")])
        self.assertEqual(self.uses(found), {("sys::f", "calc::round::Mode")})
        found = across([build(source()), self.system(code="pub fn f() { calc::round::unlisted(); }\n")])
        self.assertEqual(found["uses"], [])

    def test_features(self):
        code = "pub fn f() { calc::quick(1); }\n"
        [use] = across([build(source()), self.system(code=code)])["uses"]
        self.assertEqual(use["active"], "inactive")
        pin = f'rev = "{source().commit}", features = ["fast"]'
        [use] = across([build(source()), self.system(pin, code)])["uses"]
        self.assertEqual(use["active"], "unknown")
        [use] = across([build(source(), selection({"calc": ["fast"]})), self.system(pin, code)])["uses"]
        self.assertEqual(use["active"], "active")

    def test_moving_the_pin(self):
        old, system = build(source()), self.system()
        name = f"{self.USER}#item:sys::"
        text = FILES[self.CALC]

        def moved(changed):
            return upgrade(old, build(source({self.CALC: changed})), [system])

        body = moved(text.replace("half_even(x) + 1", "half_even(x) + 2"))
        self.assertEqual({u["source"]: u["changes"] for u in body["uses"]}, {name + "frames": ["changed"]})
        self.assertEqual(body["dependents"], [name + "twice"])
        gone = moved(text.replace("fn bump(x: i64)", "fn raise(x: i64)"))
        self.assertEqual({u["source"]: u["changes"] for u in gone["uses"]},
                         {name + "frames": ["deleted", "interface_changed"]})
        same = moved(text + "\n// A note.\n")
        self.assertEqual((same["uses"], same["dependents"], same["gaps"]), ([], [], []))
        # A system pinned elsewhere is not judged, and that is said.
        other = upgrade(build(source({self.CALC: text + "\n"})), old, [system])
        self.assertEqual((other["uses"], {g["reason"] for g in other["gaps"]}), ([], {"pinned_elsewhere"}))

    def test_refusals(self):
        index = build(source())
        self.refused("duplicate_repository", across, [index, index])
        self.refused("repository_mismatch", upgrade, index, self.system(), [])
        # An index read back from its document has digests of the names only.
        self.refused("outward_names_missing", across, [index, type(index)(self.system().document)])

    def test_addresses(self):
        for url in (f"https://{REPO}", f"https://{REPO}.git/", f"https://user@{REPO}.git", f"ssh://git@{REPO}",
                    f"git+https://{REPO}.git?rev=abc#{'a' * 40}", f"HTTPS://{REPO.upper()}"):
            with self.subTest(url):
                self.assertEqual(repository_of(url), REPO)
        self.assertNotEqual(repository_of(f"https://{REPO}-fork"), REPO)
