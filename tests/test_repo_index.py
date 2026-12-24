"""Repository index: identity, linking, invalidation and rebuild equality (#13)."""

import os
import random
import subprocess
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
    build,
    compare,
    refresh,
    selection,
    stale_keys,
)
from repo_index import python as python_items
from repo_index import rust as rust_items
from repo_index.cfg import evaluate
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
            a, b = build(real).document, build(source()).document
            self.assertEqual({**a, "repository": 0}, {**b, "repository": 0})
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
            linked(self.index, f"{REPO}#doc:schemas/b.json", f"{REPO}#doc:schemas/a.json")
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
        validate(self.index.document, "symbol/document-1.0.0.json")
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
