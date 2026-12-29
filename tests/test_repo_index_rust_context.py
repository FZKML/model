"""Revision-bound static Rust context and bounded extraction (#13)."""

from repo_index import FactCache, MemorySource, build, refresh, selection
from semantic_overlay import join
from semantic_overlay.practice import crate
from support import ContractTest

REPO = "example.invalid/synthetic/rust-context"
LIB = '''#![no_std]
mod hidden;
pub use hidden::outer;
#[cfg(feature = "fast")]
pub fn configured() { hidden::outer(); }
#[cfg(test)]
mod testing { #[test] fn check() { super::configured(); } }
'''
FILES = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\n[features]\nfast = []\n',
    "src/lib.rs": LIB,
    "src/hidden.rs": "pub fn outer() { restricted(); }\npub(in crate::hidden) fn restricted() {}\n",
    "tests/round.rs": "#[test] fn integration() {}\n",
    "src/example.py": "def outside(): return 1\n",
}


def context(index, name):
    item, = index.find(name)
    return index.rust_context(item["key"])


class StaticRustContext(ContractTest):
    def test_merged_compiler_edges_are_not_returned_as_static_context(self):
        fixture = crate(1)
        source = fixture.source()
        static = fixture.static(source)
        [item] = static.find("calc::m0::of_ring")
        self.assertIsNotNone(static.rust_context(item["key"]))
        joined = join(static, [fixture.record(source)], fixture.expected)
        self.assertIsNone(joined.index.rust_context(item["key"]))

    def test_exact_definition_target_visibility_and_linked_dependencies(self):
        source = MemorySource(REPO, FILES)
        index = build(source, selection({"demo": ["fast"]}, {"test": False}))
        found = context(index, "demo::hidden::outer")
        definition = found["definition"]
        self.assertEqual((definition["repo"], definition["commit"], definition["tree"]), (REPO, source.commit, source.tree))
        self.assertEqual((definition["path"], definition["span"]), ("src/hidden.rs", [1, 1]))
        self.assertEqual(found["visibility"], "pub")
        self.assertEqual(found["enclosing_modules"][-1], {"name": "demo::hidden", "visibility": "private"})
        self.assertEqual(found["target"]["no_std"], "declared")
        self.assertEqual(found["target"]["features"], ["fast"])
        dependency, = [row for row in found["dependencies"] if row["kind"] == "references"]
        self.assertEqual(dependency["confidence"], "resolved")
        self.assertEqual((dependency["target"]["span"], dependency["target"]["blob"]), ([2, 2], definition["blob"]))
        self.assertEqual(context(index, "demo::hidden::restricted")["visibility"], "pub(in crate::hidden)")
        self.assertEqual(found["evidence"], "static")
        self.assertIsNone(context(index, "outside"))

    def test_target_changes_and_refresh_preserve_exact_results(self):
        cache = FactCache()
        original = MemorySource(REPO, FILES)
        before = build(original, selection({"demo": []}, {"test": False}), cache=cache)
        files = {**FILES, "src/lib.rs": LIB.replace("#![no_std]", '#![cfg_attr(feature = "fast", no_std)]')}
        newer = MemorySource(REPO, files, message="updated synthetic source")
        options = selection({"demo": ["fast"]}, {"test": True})
        after = refresh(before, newer, cache, chosen=options).index
        self.assertEqual(after.digest, build(newer, options).digest)
        self.assertEqual(context(before, "configured")["definition"]["active"], "inactive")
        self.assertEqual(context(after, "configured")["definition"]["active"], "active")
        self.assertNotEqual(context(before, "outer")["definition"]["index"], context(after, "outer")["definition"]["index"])
        self.assertEqual(context(after, "outer")["target"]["no_std"], "conditional")
        unit = context(after, "demo::testing::check")
        self.assertTrue(unit["test"])
        self.assertEqual(unit["target"]["kind"], "lib")
        integration = context(after, "integration")
        self.assertTrue(integration["test"])
        self.assertEqual((integration["target"]["kind"], integration["target"]["no_std"]), ("test", "not_declared"))

    def test_structural_limits_and_cfg_attr_that_does_not_declare_no_std(self):
        source = MemorySource(REPO, {
            **FILES, "src/lib.rs": '#![cfg_attr(feature = "no_std", allow(dead_code))]\nfn available() {}',
            "broken.rs": "fn", "deep.rs": "(" * 129 + ")" * 129,
        })
        index = build(source)
        self.assertEqual(context(index, "available")["target"]["no_std"], "not_declared")
        skipped = {row["path"]: row["reason"] for row in index.document["skipped"]}
        self.assertEqual(skipped["broken.rs"], "parse-error:incomplete function")
        self.assertEqual(skipped["deep.rs"], "parse-error:nesting limit")
