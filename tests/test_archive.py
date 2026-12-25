"""Catalogue behaviour, including every way a walk can go blind (#7)."""

import io
import json
import struct
import zipfile
from unittest import mock

from archive_support import PACK, SCOPES, Memory, example, zipped
from support import NOW, ContractTest

from archive import Item, Page, compare, read_members, submissions, summary, walk
from fzkml_common import sha256


def run(provider, scopes=None):
    return walk(provider, scopes or SCOPES, observed_at=NOW)


def codes(catalogue):
    return {gap["code"] for gap in catalogue["gaps"]}


class Catalogue(ContractTest):
    def test_identical_bytes_are_one_asset_with_several_occurrences(self):
        catalogue = run(example())
        asset = "bytes:" + sha256(PACK)[7:]
        rows = [r for r in catalogue["occurrences"] if r["asset"] == asset]
        self.assertEqual(
            {(r["scope"], r["object"], r["via"]) for r in rows},
            {
                ("core", "pack-1", "direct"),
                ("core", "pack-2", "direct"),
                ("os", "pack-1", "shortcut"),
            },
        )
        self.assertEqual([a["id"] for a in catalogue["assets"]].count(asset), 1)

    def test_restricted_items_are_never_read(self):
        provider = example()
        row = next(r for r in run(provider)["occurrences"] if r["object"] == "secret")
        self.assertEqual((row["disposition"], row["asset"]), ("restricted", None))
        self.assertNotIn("secret", provider.reads)
        member = [m for m in read_members(PACK) if m["path"] == "evaluator-only.csv"]
        self.assertEqual(member[0]["digest"], None)

    def test_restricted_folder_is_never_listed(self):
        for name, scope, link in (
            ("Held-out answers", "x", None),
            ("ModelAnswers", "x", None),
            ("Notes", "x", "Answer keys"),
            ("Notes", "evaluator_only", None),
        ):
            with self.subTest(name=name, scope=scope, link=link):
                provider = Memory(
                    {
                        "r": [Item("f", name, "folder")]
                        if link is None
                        else [Item("s", link, "shortcut", target="f")],
                        "f": [Item("g", "Set 1", "folder")],
                        "g": [Item("q", "q1.json", "file")],
                    },
                    {"q": b"x"},
                )
                listed, page = [], provider.page
                provider.page = lambda key, token: listed.append(key) or page(key, token)
                item = provider.item
                provider.item = lambda key: Item(key, name, "folder") if key == "f" else item(key)
                catalogue = run(provider, {scope: "r"})
                self.assertEqual((provider.reads, catalogue["occurrences"]), ([], []))
                self.assertNotIn("f", listed)
                self.assertEqual(codes(catalogue), {"restricted_folder"})
                self.assertFalse(summary(catalogue)["complete"])

    def test_route_of_a_folder_reaches_everything_below(self):
        provider = Memory(
            {
                "r": [Item("f", "Connection tests", "folder")],
                "f": [Item("g", "Day 1", "folder")],
                "g": [Item("q", "log.txt", "file"), Item("a", "Answers.txt", "file")],
            },
            {"q": b"x", "a": b"x"},
        )
        rows = {r["object"]: r["disposition"] for r in run(provider, {"x": "r"})["occurrences"]}
        self.assertEqual((rows, provider.reads), ({"q": "transport", "a": "restricted"}, []))

    def test_restricted_root(self):
        provider = Memory({"answers": [Item("q", "q1.json", "file")]}, {"q": b"x"})
        self.assertEqual(codes(run(provider, {"x": "answers"})), {"restricted_folder"})
        self.assertEqual(codes(run(provider, {"x": "gone"})), {"not_found"})
        self.assertEqual(provider.reads, [])

    def test_native_revision_and_export_stay_distinct(self):
        catalogue = run(example())
        rows = {r["object"]: r for r in catalogue["occurrences"]}
        self.assertTrue(rows["doc-1"]["asset"].startswith("native:"))
        self.assertTrue(rows["pdf-1"]["asset"].startswith("bytes:"))
        self.assertNotEqual(rows["pdf-1"]["export_of"]["asset"], rows["doc-1"]["asset"])
        self.assertIn("stale_export", codes(catalogue))

    def test_shortcut_loop_ends_and_is_reported(self):
        self.assertIn("shortcut_loop", codes(run(example())))
        broken = Memory(
            {
                "r": [
                    Item("s", "s", "shortcut", target="gone"),
                    Item("t", "t", "shortcut", target="s"),
                ]
            },
            {},
        )
        self.assertEqual(codes(run(broken, {"x": "r"})), {"shortcut_broken", "shortcut_chain"})

    def test_fan_out_and_depth_are_bounded(self):
        def links(level):
            return [
                Item(f"s{level}{side}", "s", "shortcut", target=f"f{level + 1}") for side in "ab"
            ]

        fan = Memory({**{f"f{n}": links(n) for n in range(40)}, "f40": []}, {})
        with mock.patch("archive.catalogue.MAX_VISITS", 500):
            self.assertEqual(codes(run(fan, {"x": "f0"})), {"walk_limit"})
        deep = {f"d{n}": [Item(f"d{n + 1}", "d", "folder")] for n in range(5000)}
        self.assertEqual(codes(run(Memory({**deep, "d5000": []}, {}), {"x": "d0"})), {"walk_limit"})

    def test_blind_spots_are_visible(self):
        for change, code in (("lost", "page_unreadable"), ("denied", "access_denied")):
            provider = example()
            getattr(provider, change).add("root-core")
            catalogue = run(provider)
            self.assertIn(code, codes(catalogue))
            self.assertFalse(summary(catalogue)["complete"])

    def test_incomplete_listing_is_reported(self):
        provider = example()
        provider.page = lambda container, token: Page((), None, complete=False)
        self.assertEqual(codes(run(provider)), {"pagination_lost"})

    def test_repeating_page_token_ends(self):
        provider = example()
        provider.page = lambda container, token: Page((), "1")
        self.assertEqual(codes(run(provider)), {"pagination_lost"})

    def test_lost_permission_is_unknown_and_deletion_is_removed(self):
        first = run(example())
        gone = example()
        gone.folders["root-os"].pop()
        self.assertEqual(
            {k: len(v) for k, v in compare(first, run(gone)).items()},
            {"added": 0, "removed": 1, "unknown": 0},
        )
        blind = example()
        blind.denied.add("root-os")
        change = compare(first, run(blind))
        self.assertEqual((change["removed"], len(change["unknown"])), ([], 2))
        self.assertEqual(len(compare(first, run(example(), {"core": "root-core"}))["unknown"]), 2)

    def test_declared_digest_is_checked(self):
        for declared, state in ((sha256(b"x"), "catalogued"), (sha256(b"y"), "quarantined")):
            provider = Memory(
                {"r": [Item("f", "f", "file", declared_digest=declared)]}, {"f": b"x"}
            )
            self.assertEqual(run(provider, {"x": "r"})["occurrences"][0]["disposition"], state)

    def test_nothing_is_permitted_by_default(self):
        self.assertTrue(all(r["permitted"] == [] for r in run(example())["occurrences"]))

    def test_summary_repeats_no_private_value(self):
        provider = example()
        catalogue = run(provider)
        text = json.dumps(summary(catalogue))
        private = {
            r[k] for r in catalogue["occurrences"] for k in ("object", "place", "parent", "id")
        }
        private |= {a["id"] for a in catalogue["assets"]}
        private |= {m["path"] for a in catalogue["assets"] for m in a["members"] or ()}
        self.assertEqual([value for value in private if value in text], [])
        self.assertEqual(summary(catalogue)["members_also_stored_alone"], 1)


class Submissions(ContractTest):
    def test_copies_are_not_independent(self):
        found = submissions(
            {"a": ["1", "2"], "b": ["2", "1"], "c": ["2", "3"], "d": ["4"], "e": []}
        )
        self.assertEqual(
            {k: v["status"] for k, v in found.items()},
            {
                "a": "same_submission",
                "b": "same_submission",
                "c": "overlapping",
                "d": "distinct_content",
                "e": "no_evidence",
            },
        )


class Members(ContractTest):
    def test_hostile_archives_are_refused(self):
        for name in ("../x", "/x", "a\\b", "a//b", "c:x"):
            self.refused("ambiguous_path", read_members, zipped({name: b""}))
        self.refused("ambiguous_path", read_members, zipped({"a": b"", "A": b""}))
        self.refused("archive_unreadable", read_members, b"not a zip")
        self.refused("archive_unreadable", read_members, PACK[:-30])
        self.refused("archive_unreadable", read_members, PACK.replace(b"notesPK", b"nOtesPK"))

    def test_bombs_and_links(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("zeros", b"\0" * (4 << 20))
        self.refused("archive_limit", read_members, buffer.getvalue())
        lying = buffer.getvalue().replace(struct.pack("<L", 4 << 20), struct.pack("<L", 10))
        self.refused("archive_unreadable", read_members, lying)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            link = zipfile.ZipInfo("link")
            link.external_attr = 0o120777 << 16
            archive.writestr(link, "/etc/passwd")
        self.refused("archive_link", read_members, buffer.getvalue())


class HostileMembers(ContractTest):
    def test_corrupt_data_is_a_gap_for_every_method(self):
        for method in (zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", method) as archive:
                archive.writestr("a", b"abc" * 500)
            data = bytearray(buffer.getvalue())
            for at in range(35, 60):
                data[at] ^= 0xFF
            with self.subTest(method):
                self.refused("archive_unreadable", read_members, bytes(data))
