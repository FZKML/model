"""An index, a signature and a green check are three things, and none is a review (#33)."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fzkml_common import Record, seal
from gen.unsafe import ADDED, BASE, CFG, index, maintainer, pair, review
from os_assurance.unsafe_review import activate, assess, change, evaluate, inventory, lex, rust_files, scan
from support import NOW, ContractTest, note


class Accepts:
    def accepts(self, record: Record) -> bool:
        return True


class Verified:
    """Stands in for #6: every reviewer is who they say, and qualified."""

    def identity_verified(self, review: Record) -> bool:
        return True

    def qualified_independent(self, review: Record) -> bool:
        return True


def kinds(text: str, path: str = "src/lib.rs") -> list[str]:
    return [site["kind"] for site in scan(path, text)]


class Scan(ContractTest):
    def test_every_kind(self) -> None:
        for text, expected in (
            ("fn f() { unsafe { g() } }", ["unsafe_block"]),
            ("unsafe fn f() {}", ["unsafe_fn"]),
            ('pub unsafe extern "C" fn f() {}', ["unsafe_fn"]),
            ("unsafe impl Send for T {}", ["unsafe_impl"]),
            ("unsafe trait T {}", ["unsafe_trait"]),
            ('extern "C" { fn f(); }', ["extern_block"]),
            ('unsafe extern "C" { fn f(); }', ["extern_block"]),
            ("static mut X: u8 = 0;", ["static_mut"]),
            ('fn f() { unsafe { core::arch::asm!("nop") } }', ["unsafe_block", "asm"]),
            ('core::arch::global_asm!("nop");', ["global_asm"]),
            ("#[unsafe(no_mangle)] fn f() {}", ["unsafe_attr"]),
            ("macro_rules! m { () => { unsafe { f() } } }", ["macro_def", "unsafe_block"]),
            ('extern "C" fn callback() {}', []),
            ("type F = unsafe fn(u8);", []),
        ):
            self.assertEqual(sorted(kinds(text)), sorted(expected), text)
        self.assertEqual(kinds("fn main() {}", "crate/build.rs"), ["build_script"])
        self.assertEqual(kinds("fn main() {}", "crate/src/build.rs"), [])

    def test_text_that_only_looks_unsafe(self) -> None:
        for text in ('fn f() { "unsafe { }" ; }', "// unsafe { }\nfn f() {}", "/* /* unsafe {} */ unsafe {} */",
                     'fn f() { r#"unsafe { " }"# ; }', "fn f<'a>(x: &'a u8) -> char { '{' }"):
            self.assertEqual(kinds(text), [], text)

    def test_unreadable_source_is_an_error(self) -> None:
        for text in ("fn f( {", "/* open", 'fn f() { "open }', "fn f() }"):
            self.refused("unreadable_source", scan, "src/lib.rs", text)
        self.assertEqual([token.text for token in lex("r#fn")[0]], ["fn"])

    def test_documentation_and_obligations(self) -> None:
        block = scan("src/lib.rs", BASE)[0]
        self.assertTrue(block["documented"])
        self.assertEqual(block["obligations"], ["aliasing", "alignment", "initialization"])
        self.assertFalse(scan("src/lib.rs", BASE.replace("SAFETY:", "note"))[0]["documented"])
        by_kind = {site["kind"]: site for site in scan("src/lib.rs", ADDED)}
        self.assertTrue(by_kind["unsafe_fn"]["obligations"])
        self.assertIn("ordering", by_kind["asm"]["obligations"])
        self.assertEqual(by_kind["asm"]["item"], "mask")

    def test_ids_ignore_position_and_follow_content(self) -> None:
        ids = [site["id"] for site in scan("src/lib.rs", BASE)]
        self.assertEqual([site["id"] for site in scan("src/lib.rs", "\n\n// moved\n" + BASE)], ids)
        self.assertNotEqual([site["id"] for site in scan("src/lib.rs", BASE.replace("p.read", "p.other"))], ids)
        twice = scan("src/lib.rs", "fn f() { unsafe { g() } unsafe { g() } }")
        self.assertEqual(len({site["id"] for site in twice}), 2)

    def test_cfg(self) -> None:
        active, known = frozenset(CFG), frozenset({"target_arch", "target_os"})
        for predicate, expected in (
            ('target_arch = "x86_64"', "YES"), ('target_arch = "aarch64"', "NO"), ("not(unix)", "UNKNOWN"),
            ('any(unix, target_os = "none")', "YES"), ('all(unix, target_os = "linux")', "NO"),
            ("all()", "YES"), ("any()", "NO"), ('feature = "x"', "UNKNOWN"),
        ):
            self.assertEqual(evaluate(predicate, active, known), expected, predicate)
        for predicate in ("", "not(a, b)", "all(a", "a b"):
            self.refused("malformed_cfg", evaluate, predicate, active, known)
        nested = '#[cfg(target_os = "linux")] mod m { #[cfg(unix)] fn f() { unsafe { g() } } }'
        self.assertEqual(activate(scan("a.rs", nested)[0], CFG), "NO")
        self.assertEqual(activate(scan("a.rs", "#![cfg(unix)] fn f() { unsafe { g() } }")[0], CFG), "UNKNOWN")


    def test_a_cfg_ends_with_what_it_covers(self) -> None:
        other = '#[cfg(target_arch = "aarch64")]'
        for text in (
            f"struct S {{ {other} a: u8, b: *mut u8 }} unsafe impl Send for S {{}}",
            f"struct S {{ {other} pub(crate) a: fn(u8) -> u8 }} unsafe impl Send for S {{}}",
            f"enum E {{ {other} A, B }} unsafe impl Send for E {{}}",
            f"fn f(x: u8) {{ match x {{ {other} 1 => 1, _ => unsafe {{ g() }} }} }}",
            f"fn f({other} a: u8) {{ unsafe {{ g() }} }}",
            f"pub fn wipe<{other} T>(p: *mut u8) {{ unsafe {{ p.write(0) }} }}",
            f"fn w<A, {other} T: Into<A>>() {{ unsafe {{ g() }} }}",
            f"fn w<{other} const N: usize>() {{ unsafe {{ g() }} }}",
            f"fn w<T, {other} #[x] const N: usize>() {{ unsafe {{ g() }} }}",
            f"fn w<{other} 'a>() {{ unsafe {{ g() }} }}",
            f"fn w<T>() where {other} T: Copy {{ unsafe {{ g() }} }}",
            f"fn w<T>() where T: Copy, {other} T: Copy {{ unsafe {{ g() }} }}",
            f"fn f() {{ let c = |a: u8, {other} b: u8| {{ unsafe {{ g() }} }}; }}",
            f"fn f() {{ let c = |{other} b| unsafe {{ g() }}; }}",
            f"impl<{other} T> S {{ fn f() {{ unsafe {{ g() }} }} }}",
        ):
            self.assertEqual([activate(site, CFG) for site in scan("a.rs", text)], ["YES"], text)
        for text in (f"{other} pub fn f<A, B>(a: A) where B: C, A: C {{ unsafe {{ g() }} }}",
                     f"{other} impl<A, B> T for S<A, B> {{ fn f() {{ unsafe {{ g() }} }} }}",
                     f"fn f() {{ match x {{ {other} 1 => {{ unsafe {{ g() }} }} _ => 1 }} }}"):
            self.assertEqual([activate(site, CFG) for site in scan("a.rs", text)], ["NO"], text)
        for text in (f"{other} #[inline] unsafe fn f() {{}}", f"#[inline] {other} unsafe fn f() {{}}",
                     f"fn f() {{ x(); {other} unsafe {{ g() }} }}",
                     f"fn f() {{ match x {{ 1 => 1, {other} 2 => {{ unsafe {{ g() }} }} }} }}"):
            self.assertEqual([activate(site, CFG) for site in scan("a.rs", text)], ["NO"], text)

    def test_cfg_never_says_no_without_knowing(self) -> None:
        debug = [*CFG, "debug_assertions"]
        for predicate, expected in (("not(debug_assertions)", "UNKNOWN"), ("debug_assertions", "UNKNOWN"),
                                    ('target_arch = r"x86_64"', "YES"), ('target_arch = r#"x86_64"#', "YES"),
                                    ('target_arch = "\\x78"', "UNKNOWN"), ("test", "NO")):
            site = scan("a.rs", f"#[cfg({predicate})] fn f() {{ unsafe {{ g() }} }}")[0]
            self.assertEqual(activate(site, debug), expected, predicate)
        self.refused("malformed_cfg", evaluate, "not(" * 2000 + "unix" + ")" * 2000, frozenset(), frozenset())
        self.refused("unreadable_source", scan, "a.rs", "#[cfg]\nfn f() {}")

    def test_unusual_syntax_is_still_listed(self) -> None:
        for text, expected in (
            ("fn f() { unsafe\u200e{ g() } }", ["unsafe_block"]),
            ('include!("ports.inc");', ["include"]),
            ("#[test_case(unsafe { g() })] fn f() {}", ["unsafe_block"]),
            ("#[unsafe(ffi_pure)] fn f() {}", ["unsafe_attr"]),
            ("#[cfg_attr(unix, unsafe(no_mangle))] fn f() {}", ["unsafe_attr"]),
            ("unsafe auto trait T {}", ["unsafe_other"]),
            ("struct S { unsafe a: u8 }", ["unsafe_other"]),
            ("pub macro m($x:expr) { $x }", ["macro_def"]),
            ("#[proc_macro] pub fn m(x: T) -> T { x }", ["macro_def"]),
            ("unsafe fn", ["unsafe_fn"]),
        ):
            if text == "unsafe fn":
                self.refused("unreadable_source", scan, "a.rs", text)
            else:
                self.assertEqual(kinds(text), expected, text)
        self.assertEqual(kinds("fn main() {}", "libsrc/build.rs"), ["build_script"])
        self.assertEqual(kinds("type F = unsafe extern \"C\" fn(u8);"), [])


class Inventory(ContractTest):
    def test_exact_revision_from_git_objects(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            def git(*arguments: str) -> str:
                return subprocess.run(
                    ["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                     "-c", "commit.gpgsign=false", *arguments],
                    check=True, capture_output=True, text=True).stdout.strip()

            git("init", "-q")
            Path(folder, "lib.rs").write_text(BASE, encoding="utf-8")
            Path(folder, "note.txt").write_text("unsafe { }", encoding="utf-8")
            Path(folder, "link.rs").symlink_to("lib.rs")
            git("add", ".")
            git("commit", "-qm", "synthetic")
            commit = git("rev-parse", "HEAD")
            Path(folder, "lib.rs").write_text("changed after the commit", encoding="utf-8")
            tree, files = rust_files(folder, commit)
            self.assertEqual(list(files), ["lib.rs"])
            self.assertEqual(files["lib.rs"][1].decode(), BASE)
            record = inventory(repository="github.com/fzkml/synthetic", commit=commit, tree=tree, files=files,
                               triple="x86_64-unknown-none", cfg=CFG, created_at=NOW)
            self.assertEqual(record["payload"]["files"][0]["blob"], git("rev-parse", "HEAD:lib.rs"))
            self.refused("source_unavailable", rust_files, folder, "0" * 40)

    def test_unreadable_file_is_listed(self) -> None:
        for broken in ("fn f( {", b"\xff"):
            record = index("a", {"src/lib.rs": BASE, "src/broken.rs": broken})
            self.assertEqual(record["payload"]["unreadable"], ["src/broken.rs"])
            self.assertIn("unreadable_files", record["envelope"]["decision"]["reasons"])

    def test_change_leaves_out_other_targets(self) -> None:
        base, head = pair()
        added = change(base, head)["added"]
        self.assertEqual(sorted(name.split("#")[2] for name in added), ["asm", "unsafe_block", "unsafe_fn"])
        self.refused("target_mismatch", change, base, index("b", {}, triple="aarch64-unknown-none"))
        other = [*CFG, "panic=\"abort\""]
        moved = change(index("a", {"src/lib.rs": BASE}, other), index("b", {"src/lib.rs": BASE + ADDED}, other))
        self.assertEqual(moved["added"], added)
        self.assertNotEqual(moved["change"], change(base, head)["change"])


class Assess(ContractTest):
    def setUp(self) -> None:
        self.base, self.head = pair()

    def assess(self, *reviews: Record, **options: Any) -> tuple[dict[str, Any], str, set[str]]:
        settings: dict[str, Any] = {"created_at": NOW, "authors": ["human:synthetic-author"],
                                    "reviewers": Verified(), "acceptance": Accepts(),
                                    "maintainers": ["human:synthetic-maintainer"]}
        found = assess(self.base, self.head, reviews=reviews, **{**settings, **options})
        decision = found["envelope"]["decision"]
        return found["payload"], decision["outcome"], set(decision["reasons"])

    def test_complete_independent_review(self) -> None:
        found, outcome, _ = self.assess(review(self.base, self.head))
        self.assertEqual((outcome, found["uncovered"]), ("PASS", []))

    def test_nobody_is_verified_by_default(self) -> None:
        _, outcome, reasons = self.assess(review(self.base, self.head), reviewers=None)
        self.assertEqual(outcome, "NO_DECISION")
        self.assertIn("independent_review_missing", reasons)

    def test_label_signature_and_green_workflow_are_not_review(self) -> None:
        green = {"name": "unsafe-review", "head": "b" * 40, "conclusion": "success"}
        found, outcome, reasons = self.assess(maintainer(self.base, self.head), label=True, trusted_workflow=green)
        self.assertEqual(found["facts"], {
            "inventory_complete": True, "label": True, "maintainer_signature": True,
            "trusted_workflow": True, "independent_review": False})
        self.assertEqual(outcome, "NO_DECISION")
        self.assertEqual(reasons, {"independent_review_missing", "maintainer_signature_is_not_independent",
                                   "green_workflow_is_not_review"})
        for change_ in ({"name": "unsafe-advisory"}, {"head": "a" * 40}, {"conclusion": "skipped"}):
            facts = self.assess(trusted_workflow={**green, **change_})[0]["facts"]
            self.assertFalse(facts["trusted_workflow"])

    def test_reviews_that_do_not_count(self) -> None:
        for change_, reason in (
            ({"head": "c" * 40}, "stale_head"), ({"base": "c" * 40}, "stale_base"),
            ({"change": "sha256:" + "0" * 64}, "wrong_diff"), ({"target": "aarch64-unknown-none"}, "wrong_target"),
            ({"sites": ["src/lib.rs#elsewhere"]}, "unknown_site"),
            ({"reviewer": "human:synthetic-author"}, "reviewer_is_author"),
            ({"qualification": None}, "independence_unverified"),
        ):
            found, outcome, _ = self.assess(review(self.base, self.head, **change_))
            self.assertEqual(outcome, "NO_DECISION")
            self.assertIn(reason, found["reviews"][0]["reasons"])
            self.assertFalse(found["reviews"][0]["counted"])
        for change_, reason in (({"identity": "platform_account"}, "not_signed"),
                                ({"reviewer": "human:someone"}, "not_a_listed_maintainer")):
            found, _, _ = self.assess(maintainer(self.base, self.head, **change_))
            self.assertIn(reason, found["reviews"][0]["reasons"])
            self.assertFalse(found["facts"]["maintainer_signature"])

    def test_no_listed_maintainer_means_no_signature(self) -> None:
        # The state of fzkml-os main at the inspected commit: its key list is empty.
        found, _, _ = self.assess(maintainer(self.base, self.head), maintainers=[])
        self.assertFalse(found["facts"]["maintainer_signature"])

    def test_incomplete_coverage(self) -> None:
        sites = change(self.base, self.head)["added"]
        found, outcome, reasons = self.assess(review(self.base, self.head, sites=sites[:1]))
        self.assertEqual((found["uncovered"], outcome), (sites[1:], "NO_DECISION"))
        self.assertIn("independent_review_incomplete", reasons)
        self.head = index("b", {"src/lib.rs": BASE + ADDED, "src/x.rs": "fn f( {"})
        _, outcome, reasons = self.assess(review(self.base, self.head))
        self.assertEqual((outcome, reasons), ("NO_DECISION", {"inventory_incomplete"}))

    def test_the_author_comes_from_the_caller(self) -> None:
        sites = change(self.base, self.head)["added"]
        x, y = "human:x", "human:y"
        half = [review(self.base, self.head, reviewer=x, author=y, sites=sites[:1]),
                review(self.base, self.head, reviewer=y, author=x, sites=sites[1:])]
        for authors in ([x, y], [x], [y], ["human:synthetic-author"]):
            self.assertEqual(self.assess(*half, authors=authors)[1], "NO_DECISION")
        self.refused("author_unknown", self.assess, authors=[])
        good = review(self.base, self.head)
        posted = seal(kind="unsafe.review", subject_id="synthetic:review", payload=good["payload"],
                      purpose="synthetic_test", actor={"id": "human:synthetic-author", "role": "reviewer"},
                      policy_epoch=0, created_at=NOW)
        found, outcome, _ = self.assess(posted)
        self.assertEqual((found["reviews"][0]["reasons"], outcome), (["statement_by_someone_else"], "NO_DECISION"))
        self.assertFalse(self.assess(trusted_workflow={"name": "unsafe-review"})[0]["facts"]["trusted_workflow"])

    def test_rejection(self) -> None:
        approve, reject = review(self.base, self.head), review(self.base, self.head, verdict="REJECT")
        self.assertEqual(self.assess(approve, reject)[1], "FAIL")
        # A rejection nobody can attribute blocks nothing and approves nothing.
        self.assertEqual(self.assess(reject, reviewers=None)[1], "NO_DECISION")

    def test_removed_sites_need_review_too(self) -> None:
        self.base, self.head = index("a", {"src/lib.rs": BASE + ADDED}), index("b", {"src/lib.rs": BASE})
        found, outcome, _ = self.assess()
        self.assertEqual((len(found["uncovered"]), outcome), (3, "NO_DECISION"))

    def test_no_change_is_not_a_pass(self) -> None:
        self.head = index("b", {"src/lib.rs": BASE})
        self.assertEqual(self.assess()[1:], ("NO_DECISION", {"no_unsafe_change"}))

    def test_other_records_are_refused(self) -> None:
        self.refused("unknown_kind", assess, note(), self.head, created_at=NOW,
                     authors=["human:synthetic-author"])
        self.refused("unknown_kind", self.assess, note())


if __name__ == "__main__":
    unittest.main()
