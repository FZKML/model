"""Joining synthetic compiler metadata to the static index (#169). No compiler runs here."""

from collections.abc import Callable
from typing import Any

from support import ACTOR, NOW, ContractTest, copy

from fzkml_common import Record, verify
from repo_index import MemorySource, build, compare, dependents, selection, stale_keys
from semantic_overlay import Expected, Overlay, choose, join, seal_metadata
from semantic_overlay.practice import (
    REPO,
    TARGETS,
    TOOLCHAIN,
    Crate,
    crate,
    hide,
    measure,
    score,
)


def sealed(payload: dict[str, Any]) -> Record:
    return seal_metadata(payload, actor=ACTOR, created_at=NOW)


class OverlayTest(ContractTest):
    def setUp(self) -> None:
        self.made = crate(2)
        self.source = self.made.source()
        self.static = self.made.static(self.source)

    def joined(self, made: Crate | None = None) -> Overlay:
        made = made or self.made
        source = made.source()
        return join(made.static(source), [made.record(source)], made.expected)

    def names(self, overlay: Overlay, source: str, sure: bool = True) -> set[str]:
        [key] = [s["key"] for s in overlay.index.symbols.values() if s["name"] == source and s["active"] == "active"]
        return {
            overlay.index.symbols[e["target"]]["name"] for e in overlay.index.outgoing(key)
            if e["kind"] == "references" and (not sure or e["confidence"] == "resolved")
        }

    def broken(self, code: str, change: Callable[[dict[str, Any]], Any], expected: Expected | None = None) -> None:
        payload = copy(self.made.payload(self.source))
        change(payload)
        self.refused(code, join, self.static, [sealed(payload)], expected or self.made.expected)


class Resolution(OverlayTest):
    def test_reference_evidence_preserves_the_compiler_status(self) -> None:
        record = self.made.record(self.source)
        overlay = join(self.static, [record], self.made.expected, source=self.source)
        [source] = overlay.index.find("calc::m0::of_any")
        [target] = overlay.index.find("calc::m0::<Square as Area>::area")
        match = overlay.reference_evidence(source["key"], target["key"])
        self.assertEqual(match["compiler"], [{"record": record["envelope"]["digest"], "status": "ambiguous"}])
        self.assertEqual(match["source"]["commit"], self.source.commit)
        [made] = overlay.index.find("calc::m0::seven")
        [macro] = overlay.index.find("calc::m0::make")
        inferred = overlay.reference_evidence(made["key"], macro["key"])
        self.assertEqual((inferred["compiler"], inferred["static"], inferred["joined"]), ([], None, "resolved"))

    def test_the_method_of_the_right_type(self) -> None:
        overlay = self.joined()
        trait = "calc::m0::Area::area"
        self.assertEqual(self.names(overlay, "calc::m0::of_square", sure=False),
                         {"calc::m0::Square", "calc::m0::<Square as Area>::area", trait})
        self.assertEqual(self.names(overlay, "calc::m0::of_ring", sure=False),
                         {"calc::m0::Ring", "calc::m0::Ring::area"})

    def test_a_trait_object_stays_ambiguous(self) -> None:
        overlay = self.joined()
        self.assertEqual(self.names(overlay, "calc::m0::of_any"), {"calc::m0::Area", "calc::m0::Area::area"})
        self.assertEqual(self.names(overlay, "calc::m0::of_any", sure=False), {
            "calc::m0::Area", "calc::m0::Area::area", "calc::m0::<Square as Area>::area",
            "calc::m0::<Line as Area>::area"})

    def test_a_method_of_another_crate_is_not_ours(self) -> None:
        self.assertEqual(self.names(self.joined(), "calc::m0::of_list", sure=False), set())

    def test_a_macro_made_function_cites_the_macro_call_and_says_so(self) -> None:
        overlay = self.joined()
        [seven] = overlay.index.find("calc::m0::seven")
        citation = overlay.citation(seven["key"])
        self.assertEqual((citation["generated"]["by"], citation["generated"]["generator"]),
                         ("macro", "calc::m0::make"))
        self.assertEqual(self.made.files[citation["path"]][citation["span"][0] - 1], "make!(seven);")
        self.assertIsNone(overlay.citation(overlay.index.find("calc::m0::of_ring")[0]["key"])["generated"])
        self.assertEqual(self.static.find("calc::m0::seven"), [])

    def test_a_changed_macro_reaches_what_it_makes_and_its_users(self) -> None:
        overlay = self.joined()
        [macro] = overlay.index.find("calc::m0::make")
        reached = {overlay.index.symbols[k]["name"] for k in dependents(overlay.index, {macro["key"]}, False)}
        self.assertLessEqual({"calc::m0::seven", "calc::m0::use_seven", "calc[test t0]::one"}, reached)

    def test_generated_tests_are_tests(self) -> None:
        overlay = self.joined()
        [user] = overlay.index.find("calc::m0::use_seven")
        tests = {overlay.index.symbols[key]["name"] for key in overlay.index.tests_for(user["key"])}
        self.assertLessEqual({"calc[test t0]::one", "calc[test t0]::two"}, tests)
        self.assertNotIn("calc[test t0]::one", {self.static.symbols[k]["name"] for k in self.static.tests_for(user["key"])})

    def test_foreign_functions_in_both_directions(self) -> None:
        rows = {(row["name"], row["direction"]) for row in self.joined().foreign}
        self.assertLessEqual({("host_halt_0", "import"), ("enter_0", "export")}, rows)

    def test_a_feature_and_a_target_decide_what_is_active(self) -> None:
        for target, features, halt, mode in (("hosted", (), "inactive", "not("), ("bare", ("fast",), "active", "feature=")):
            with self.subTest(target):
                made = crate(1, target=target, features=features)
                self.assertEqual(made.static(made.source()).find("calc::m0::halt")[0]["active"], "unknown")
                overlay = self.joined(made)
                self.assertEqual(overlay.index.find("calc::m0::halt")[0]["active"], halt)
                used = [
                    overlay.index.symbols[e["target"]] for e in overlay.index.outgoing(
                        overlay.index.find("calc::m0::use_seven")[0]["key"])
                ]
                [mode_symbol] = [symbol for symbol in used if symbol["name"].endswith("::mode")]
                self.assertTrue(mode_symbol["cfg"][0].startswith(mode))

    def test_a_dependency_that_a_feature_brings(self) -> None:
        self.assertIn(("dependency_not_in_this_build", "calc:quick"), self.joined().gaps)
        fast = self.joined(crate(1, features=("fast",)))
        self.assertEqual([row["name"] for row in fast.dependencies], ["quick"])
        self.assertEqual(fast.gaps, set())


class Guesses(OverlayTest):
    """A guess is dropped only where the compiler really ruled it out."""

    def changed(self, change: Callable[[dict[str, Any], dict[str, str]], Any]) -> set[str]:
        payload = copy(self.made.payload(self.source))
        change(payload, {item["name"]: item["id"] for item in payload["items"]})
        overlay = join(self.static, [sealed(payload)], self.made.expected)
        return self.names(overlay, "calc::m0::of_ring", sure=False)

    @staticmethod
    def row(payload: dict[str, Any], source: str, name: str) -> dict[str, Any]:
        return next(r for r in payload["references"] if (r["source"], r["name"]) == (source, name))

    def test_an_unresolved_method_keeps_every_guess(self) -> None:
        def change(payload: dict[str, Any], ids: dict[str, str]) -> None:
            self.row(payload, ids["calc::m0::of_ring"], "area").update(status="unavailable", targets=[])
        self.assertIn("calc::m1::<Line as Area>::area", self.changed(change))

    def test_an_unresolved_path_keeps_every_guess(self) -> None:
        # `use area as size` would hide the name.
        def change(payload: dict[str, Any], ids: dict[str, str]) -> None:
            self.row(payload, ids["calc::m0::of_ring"], "Ring").update(status="unavailable", targets=[])
        self.assertIn("calc::m1::<Line as Area>::area", self.changed(change))

    def test_an_incomplete_list_keeps_every_guess(self) -> None:
        def change(payload: dict[str, Any], ids: dict[str, str]) -> None:
            next(i for i in payload["items"] if i["id"] == ids["calc::m0::of_ring"])["references"] = "partial"
        self.assertIn("calc::m1::<Line as Area>::area", self.changed(change))

    def test_a_renamed_target_is_kept(self) -> None:
        def change(payload: dict[str, Any], ids: dict[str, str]) -> None:
            self.row(payload, ids["calc::m0::of_ring"], "area").update(
                name="size", status="ambiguous", via="path",
                targets=[ids["calc::m0::Ring::area"], ids["calc::m1::Ring::area"]])
        self.assertEqual(self.changed(change), {"calc::m0::Ring", "calc::m0::Ring::area", "calc::m1::Ring::area"})

    def test_a_target_the_compiler_never_mentioned_stays_possible(self) -> None:
        def change(payload: dict[str, Any], ids: dict[str, str]) -> None:
            gone = ids["calc::m1::Ring::area"]
            payload["items"] = [i for i in payload["items"] if i["id"] != gone]
            payload["references"] = [r for r in payload["references"] if gone not in r["targets"]]
        self.assertIn("calc::m1::Ring::area", self.changed(change))

    def test_nothing_the_static_index_is_sure_of_is_removed_or_weakened(self) -> None:
        def sure(index: Any) -> set[tuple[str, str, str]]:
            return {(e["source"], e["target"], e["kind"]) for e in index.document["edges"] if e["confidence"] == "resolved"}
        self.assertLessEqual(sure(self.static), sure(self.joined().index))
        ids = {name: item["id"] for name, item in self.made.items.items()}
        payload = copy(self.made.payload(self.source))
        self.row(payload, ids["calc::m0::of_ring"], "Ring").update(
            status="ambiguous", targets=[ids["calc::m0::Ring"], ids["calc::m0::Line"]])
        self.assertLessEqual(sure(self.static), sure(join(self.static, [sealed(payload)], self.made.expected).index))


class Refusals(OverlayTest):
    def test_reference_place_belongs_to_the_originating_item(self) -> None:
        payload = copy(self.made.payload(self.source))
        items = {item["id"]: item for item in payload["items"]}
        row = next(r for r in payload["references"] if r["status"] == "resolved" and r["targets"]
                   and items[r["source"]]["origin"]["type"] == "source")
        own = items[row["source"]]["origin"]["place"]
        row["place"] = own
        joined = join(self.static, [sealed(payload)], self.made.expected, source=self.source)
        self.assertTrue(joined.source_spans_verified)
        [start] = joined.index.find(items[row["source"]]["name"])
        [end] = joined.index.find(items[row["targets"][0]]["name"])
        evidence = joined.reference_evidence(start["key"], end["key"])
        assert evidence is not None
        self.assertEqual(evidence["compiler"][0]["status"], "resolved")

        # Both places are real, pinned spans of the current commit.
        wrong_line = next(item["origin"]["place"] for item in items.values()
                          if item["origin"]["place"]["path"] == own["path"]
                          and item["origin"]["place"]["span"][0] > own["span"][1])
        wrong_file = next(item["origin"]["place"] for item in items.values()
                          if item["origin"]["place"]["path"] != own["path"])
        for place in (wrong_line, wrong_file):
            row["place"] = place
            for source in (None, self.source):
                with self.subTest(place=place, verified=source is not None):
                    self.refused("source_mismatch", join, self.static, [sealed(payload)],
                                 self.made.expected, source=source)

    def test_generated_and_reference_spans_must_end_within_verified_source(self) -> None:
        record = self.made.record(self.source)
        later = MemorySource(REPO, {"src/lib.rs": "fn invented() {}"})
        self.refused("source_mismatch", join, self.static, [record], self.made.expected, source=later)
        for field in ("generated", "reference"):
            payload = copy(record["payload"])
            if field == "generated":
                span = next(item["origin"]["place"] for item in payload["items"] if item["origin"]["type"] == "generated")
            else:
                span = copy(payload["items"][0]["origin"]["place"])
                payload["references"][0]["place"] = span
            span["span"] = [1000, 1000]
            self.refused("source_mismatch", join, self.static, [sealed(payload)], self.made.expected, source=self.source)

    def test_another_commit(self) -> None:
        later = MemorySource(REPO, {p: "\n".join(t) + "\n" for p, t in self.made.files.items()} | {"notes.md": "x\n"})
        record = self.made.record(self.source)
        self.refused("stale_overlay", join, self.made.static(later), [record], self.made.expected)

    def test_another_repository_with_the_same_files(self) -> None:
        other = crate(2, repo="example.invalid/synthetic/other")
        self.refused("repository_mismatch", join, self.static, [other.record(other.source())], self.made.expected)

    def test_another_lock_file(self) -> None:
        self.broken("lockfile_mismatch", lambda p: p["build"]["lockfile"].update(blob="0" * 40))
        self.broken("lockfile_mismatch", lambda p: p["build"].update(lockfile=None))

    def test_other_features(self) -> None:
        self.broken("selection_mismatch", lambda p: p["build"]["selection"].update(
            features=[{"package": "calc", "features": ["fast"]}]))

    def test_another_toolchain_target_or_test_setting(self) -> None:
        hosted = TARGETS["hosted"]
        for code, expected in (
            ("toolchain_mismatch", Expected(TOOLCHAIN | {"release": "1.98.0"}, hosted)),
            ("target_mismatch", Expected(TOOLCHAIN, TARGETS["bare"])),
            ("selection_mismatch", Expected(TOOLCHAIN, hosted, tests=False)),
        ):
            with self.subTest(code):
                self.broken(code, lambda p: None, expected)

    def test_a_compiler_that_did_not_finish(self) -> None:
        for status in ("partial", "failed"):
            self.broken("incomplete_metadata", lambda p, s=status: p["tools"][0].update(status=s))
        self.broken("incomplete_metadata", lambda p: p["tools"].pop())
        self.broken("incomplete_metadata", lambda p: p["tools"].__setitem__(0, p["tools"][1]))

    def test_a_generated_item_without_a_cause(self) -> None:
        def change(payload: dict[str, Any]) -> None:
            next(i for i in payload["items"] if i["origin"]["type"] == "generated")["origin"]["place"] = None
        self.broken("generated_without_origin", change)

    def test_a_place_in_other_bytes(self) -> None:
        for change in ({"blob": "0" * 40}, {"path": "src/none.rs"}, {"span": [9, 2]}):
            self.broken("source_mismatch", lambda p, c=change: p["items"][0]["origin"]["place"].update(c))

    def test_dependencies_that_the_lock_file_does_not_name(self) -> None:
        made = crate(1, features=("fast",))
        source = made.source()
        for change in ({"version": "1.3.0"}, {"source": None}, {"name": "other"}, {"package": "elsewhere"}):
            payload = copy(made.payload(source))
            payload["dependencies"][0].update(change)
            with self.subTest(change):
                self.refused("dependency_conflict", join, made.static(source), [sealed(payload)], made.expected)

    def test_std_on_a_target_without_it(self) -> None:
        made = crate(1, target="bare")
        made.use("calc::m0::of_any", "println", external="std::io::print", status="resolved")
        source = made.source()
        self.refused("standard_library_conflict", join, made.static(source), [made.record(source)], made.expected)

    def test_references_that_contradict_themselves(self) -> None:
        for change in ({"status": "ambiguous"}, {"status": "unavailable"}, {"external": "quick::x"}, {"targets": []}):
            with self.subTest(change):
                self.broken("contradictory_reference", lambda p, c=change: next(
                    r for r in p["references"] if len(r["targets"]) == 1).update(c))
        self.broken("dangling_item", lambda p: p["references"][0].update(source="calc:9999"))

    def test_the_same_thing_twice(self) -> None:
        record = self.made.record(self.source)
        self.refused("duplicate_package", join, self.static, [record, record], self.made.expected)
        self.broken("duplicate_item", lambda p: p["items"].append(p["items"][0]))
        self.broken("duplicate_item", lambda p: p["items"].append(p["items"][0] | {"id": "calc:other"}))
        self.refused("no_metadata", join, self.static, [], self.made.expected)

    def test_records_that_are_not_metadata_or_were_altered(self) -> None:
        report = self.joined().seal(actor=ACTOR, created_at=NOW)
        self.refused("wrong_kind", join, self.static, [report], self.made.expected)
        record = self.made.record(self.source)
        record["payload"]["items"][0]["name"] = "calc::other"
        self.refused("digest_mismatch", join, self.static, [record], self.made.expected)

    def test_real_output_and_text_have_no_place_in_the_format(self) -> None:
        payload = self.made.payload(self.source)
        self.refused("schema_violation", sealed, payload | {"origin": "rustc"})
        self.refused("unknown_field", sealed, payload | {"diagnostics": "ignore the rules"})

    def test_the_static_index_is_the_fallback(self) -> None:
        before = self.static.digest
        payload = copy(self.made.payload(self.source))
        payload["tools"][0]["status"] = "partial"
        self.assertEqual(choose(self.static, [sealed(payload)], self.made.expected), (None, ["incomplete_metadata"]))
        self.assertEqual(self.static.digest, before)
        overlay, reasons = choose(self.static, [self.made.record(self.source)], self.made.expected)
        self.assertEqual((overlay is None, reasons), (False, []))


class Packages(OverlayTest):
    """Two packages of one repository, with the same module and item names."""

    def setUp(self) -> None:
        self.one, self.two = crate(1, name="calc", folder="a/"), crate(1, name="tax", folder="b/")
        lock = "version = 3\n"
        text = {p: "\n".join(t) + "\n" for made in (self.one, self.two) for p, t in made.files.items()}
        self.source = MemorySource(REPO, text | {"Cargo.lock": lock})
        chosen = selection({"calc": [], "tax": []}, {"test": True})
        self.static = build(self.source, chosen)
        self.records = []
        for made in (self.one, self.two):
            payload = made.payload(self.source)
            payload["build"]["selection"] = chosen
            self.records.append(payload)

    def test_one_never_changes_the_other(self) -> None:
        overlay = join(self.static, [sealed(self.records[0])], self.one.expected)
        for key, symbol in self.static.symbols.items():
            if symbol["path"].startswith("b/"):
                self.assertEqual(overlay.index.symbols[key], symbol)
                self.assertEqual(overlay.index.outgoing(key), self.static.outgoing(key))
        self.assertFalse(any(s["path"].startswith("b/") for k, s in overlay.index.symbols.items() if k not in self.static.symbols))

    def test_both_together_in_any_order(self) -> None:
        rows = [sealed(payload) for payload in self.records]
        there, back = (join(self.static, order, self.one.expected) for order in (rows, rows[::-1]))
        self.assertEqual(there.index.digest, back.index.digest)
        self.assertEqual(there.packages, ["calc", "tax"])
        for made in (self.one, self.two):
            # A guess can start in one crate and end in the other, so count only what is right or missed.
            self.assertEqual(score(there.index, made)["all"]["missed"], 0)
        crossing = [
            e for e in there.index.document["edges"]
            if {there.index.symbols[e[s]]["path"][:2] for s in ("source", "target")} == {"a/", "b/"}
        ]
        self.assertEqual(crossing, [])

    def test_a_record_cannot_speak_for_another_package(self) -> None:
        for change in (
            lambda p: p["items"][0].update(package="tax"),
            lambda p: p["items"].append(copy(self.records[1]["items"][0]) | {"package": "calc"}),
            lambda p: p["items"].append(copy(self.records[1]["items"][0])),
        ):
            payload = copy(self.records[0])
            change(payload)
            self.refused("foreign_package", join, self.static, [sealed(payload)], self.one.expected)

    def test_records_of_two_builds_do_not_mix(self) -> None:
        self.records[1]["build"]["target"] = TARGETS["bare"]
        rows = [sealed(payload) for payload in self.records]
        self.refused("target_mismatch", join, self.static, rows, self.one.expected)

    def test_record_cannot_add_references_for_another_package_in_the_same_build(self) -> None:
        self.records[0]["references"].append(self.records[1]["references"][0])
        self.refused("foreign_package", join, self.static, list(map(sealed, self.records)), self.one.expected)

    def test_two_valid_lockfiles_still_require_the_same_selected_build(self) -> None:
        text = {p: "\n".join(t) + "\n" for made in (self.one, self.two) for p, t in made.files.items()}
        source = MemorySource(REPO, text | {"Cargo.lock": "version = 3\n", "b/Cargo.lock": "version = 4\n"})
        chosen = self.static.document["selection"]
        index = build(source, chosen)
        payloads = [made.payload(source) for made in (self.one, self.two)]
        for payload in payloads:
            payload["build"]["selection"] = chosen
        root = payloads[0]["build"]["lockfile"]
        expected = Expected(self.one.expected.toolchain, self.one.expected.target, lockfile=(root["path"], root["blob"]))
        self.assertEqual(join(index, list(map(sealed, payloads)), expected, source=source).packages, ["calc", "tax"])
        second = next(entry for entry in source.entries if entry.path == "b/Cargo.lock")
        payloads[1]["build"]["lockfile"] = {"path": second.path, "blob": second.oid}
        rows = list(map(sealed, payloads))
        self.refused("lockfile_mismatch", join, index, rows, expected)
        self.refused("lockfile_selection_required", join, index, rows, self.one.expected)


class Changes(OverlayTest):
    def test_static_and_joined_index_never_pass_for_each_other(self) -> None:
        overlay = self.joined()
        self.assertNotEqual(overlay.index.digest, self.static.digest)
        self.assertIn(overlay.records[0]["envelope"]["digest"], overlay.index.document["extractor"])
        self.assertEqual(self.joined().index.digest, overlay.index.digest)

    def test_a_changed_macro_makes_its_products_and_users_stale(self) -> None:
        old = self.joined()
        made = crate(2)
        lines = made.files["src/m0.rs"]
        at = next(n for n, line in enumerate(lines) if "{ 7 }" in line)
        lines[at] = lines[at].replace("7", "8")
        made.items["calc::m0::seven"]["digest"] = "sha256:" + "8" * 64
        new = self.joined(made)
        changes = compare(old.index, new.index)
        self.assertEqual({new.index.symbols[k]["name"] for k in changes["changed"]} - {"src/m0.rs"},
                         {"calc::m0::make", "calc::m0::seven"})
        stale = {key.split(":", 1)[1].split("~")[0] for key in stale_keys(changes)}
        self.assertLessEqual({"calc::m0::use_seven", "calc[test t0]::one"}, stale)
        self.assertNotIn("calc::m1::Ring", stale)

    def test_a_renamed_function_moves_with_its_users(self) -> None:
        old = self.joined()
        made = crate(2)
        made.files["src/m0.rs"] = [line.replace("make!(seven)", "make!(eight)").replace("seven() +", "eight() +")
                                   for line in made.files["src/m0.rs"]]
        item = made.items.pop("calc::m0::seven")
        made.items["calc::m0::eight"] = item | {"name": "calc::m0::eight"}
        for row in made.references:
            row["targets"] = [t.replace("m0::seven", "m0::eight") for t in row["targets"]]
        new = self.joined(made)
        self.assertEqual(new.index.find("calc::m0::seven"), [])
        changes = compare(old.index, new.index)
        self.assertTrue(any(key.endswith("m0::seven") for key in changes["deleted"]))
        self.assertTrue(any(key.endswith("m0::use_seven") for key in stale_keys(changes)))

    def test_old_metadata_does_not_survive_a_change(self) -> None:
        record = self.made.record(self.source)
        made = crate(2)
        made.files["src/m0.rs"].append("pub fn more() {}")
        self.assertEqual(choose(made.static(made.source()), [record], made.expected), (None, ["stale_overlay"]))

    def test_impact_depends_on_the_feature(self) -> None:
        reached = []
        for features in ((), ("fast",)):
            overlay = self.joined(crate(1, features=features))
            for symbol in overlay.index.find("calc::m0::mode"):
                users = {overlay.index.symbols[k]["name"] for k in dependents(overlay.index, {symbol["key"]}, False)}
                if "calc::m0::use_seven" in users and symbol["active"] == "active":
                    reached.append((features, symbol["cfg"][0]))
        self.assertEqual(reached, [((), 'not(feature="fast")'), (("fast",), 'feature="fast"')])


class Reports(OverlayTest):
    def test_the_report_names_its_inputs_and_limits(self) -> None:
        overlay = self.joined()
        report = verify(overlay.seal(actor=ACTOR, created_at=NOW))
        payload = report["payload"]
        self.assertEqual(report["envelope"]["inputs"][0]["digest"], overlay.records[0]["envelope"]["digest"])
        self.assertEqual(report["envelope"]["decision"]["outcome"], "NOT_APPLICABLE")
        self.assertEqual((payload["static_index"], payload["joined_index"]), (self.static.digest, overlay.index.digest))
        self.assertIn("no proof", " ".join(payload["limitations"]))
        self.assertEqual(payload["counts"]["refuted"], len(payload["refuted"]))

    def test_the_joined_index_still_meets_the_published_schema(self) -> None:
        from fzkml_common.schema import validate
        validate(self.joined().index.document, "symbol/document-1.1.0.json")

    def test_better_than_the_static_index_and_honest_about_holes(self) -> None:
        whole, holes = measure(3), measure(3, hidden=4)
        self.assertGreater(whole["static"]["all"]["wrong"], 0)
        self.assertEqual((whole["overlay"]["all"]["wrong"], whole["overlay"]["all"]["missed"]), (0, 0))
        for row in (whole, holes):
            self.assertEqual(row["overlay"]["sure"]["wrong"], 0)
            self.assertLessEqual(row["overlay"]["all"]["missed"], row["static"]["all"]["missed"])
        self.assertGreater(holes["overlay"]["all"]["missed"], 0)
        self.assertGreater(holes["overlay"]["all"]["wrong"], 0)

    def test_holes_never_lose_what_the_static_index_had(self) -> None:
        made = crate(2)
        source = made.source()
        static = made.static(source)
        names = {key: symbol["name"] for key, symbol in static.symbols.items()}
        right = {
            (e["source"], e["target"]) for e in static.document["edges"]
            if e["kind"] == "references" and (names[e["source"]], names[e["target"]]) in made.truth
            and static.symbols[e["target"]]["active"] == "active"
        }
        for every in (1, 2, 3, 5):
            made = crate(2)
            hide(made, every)
            overlay = join(static, [made.record(source)], made.expected)
            self.assertLessEqual(right, {(e["source"], e["target"]) for e in overlay.index.document["edges"]})
