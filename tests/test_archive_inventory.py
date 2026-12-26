"""Archive history: what changed between walks, resuming one, and self-consistent catalogues (#7)."""

import sqlite3
import tempfile
from dataclasses import replace
from pathlib import Path

from archive_support import PACK, SCOPES, Memory, example, zipped
from support import ACTOR, ContractTest, copy

from archive import (
    Inventory,
    Item,
    Journal,
    Page,
    change_counts,
    check_lineage,
    read_members,
    walk,
)
from fzkml_common import ContractError, Ledger, seal, validate


def day(number: int) -> str:
    return f"2030-01-{number:02}T00:00:00Z"


class History(ContractTest):
    def setUp(self):
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)
        self.inventory = Inventory(self.ledger)
        self.day = 1
        self.provider = example()
        self.look()

    def catalogue(self, scopes=None, number=None):
        number = number or self.day
        return seal(
            kind="archive.catalogue", subject_id="synthetic:catalogue", purpose="indexing", actor=ACTOR,
            payload=walk(self.provider, scopes or SCOPES, observed_at=day(number)), policy_epoch=0,
            created_at=day(number),
        )

    def look(self, scopes=None):
        self.day += 1
        self.record = self.inventory.advance(self.catalogue(scopes), day(self.day))
        return change_counts(self.record)

    def states(self):
        return {place["place"]: place["state"] for place in self.record["payload"]["places"]}

    def edit(self, folder, place, **changes):
        rows = self.provider.folders[folder]
        at = next(index for index, item in enumerate(rows) if item.object == place)
        rows[at] = replace(rows[at], **changes)

    def test_first_and_unchanged_walk(self):
        self.assertEqual(change_counts(self.record), {"added": 7})
        self.assertEqual(self.look(), {})
        self.assertEqual(self.record["envelope"]["revision"], 2)

    def test_repeating_or_going_back_changes_nothing(self):
        latest = self.catalogue()
        first = self.inventory.advance(latest, day(5))
        self.assertEqual(self.inventory.advance(latest, day(9)), first)
        for number in (1, self.day):
            other = copy(latest)
            other = self.catalogue({"core": "root-core"}, number)
            self.refused("stale_catalogue", self.inventory.advance, other, day(9))
        self.assertEqual(self.inventory.head, first)

    def test_removed_and_returned(self):
        item = self.provider.folders["root-os"].pop()
        self.assertEqual(self.look(), {"removed": 1})
        self.assertEqual(self.states()["notes"], "removed")
        seen = next(p for p in self.record["payload"]["places"] if p["place"] == "notes")
        self.assertEqual(seen["last_seen"], day(2))
        self.assertEqual(self.look(), {})
        self.provider.folders["root-os"].append(replace(item, revision="2"))
        self.provider.contents["notes"] = b"other"
        self.assertEqual(self.look(), {"returned": 1, "revised": 1})
        self.assertEqual(self.states()["notes"], "present")

    def test_moved_is_not_removed_and_added(self):
        self.provider.folders["sub"].append(self.provider.folders["root-os"].pop())
        self.assertEqual(self.look(), {"moved": 1})
        [change] = self.record["payload"]["changes"]
        self.assertNotEqual(change["was"], change["place"])
        self.assertNotIn(change["was"], [place["id"] for place in self.record["payload"]["places"]])

    def test_a_second_place_is_added_not_moved(self):
        self.provider.folders["sub"].append(self.provider.folders["root-os"][1])
        self.assertEqual(self.look(), {"added": 1})

    def test_out_of_sight_is_unknown_and_not_moved(self):
        item = self.provider.folders["root-os"][1]
        self.provider.denied.add("root-os")
        self.provider.folders["sub"].append(item)
        # The old folder cannot be read, so nobody can say whether the item left it.
        self.assertEqual(self.look(), {"unknown": 2, "added": 1})
        self.assertFalse(self.record["payload"]["complete"])
        self.provider.denied.clear()
        self.assertEqual(self.look(), {"seen_again": 2})

    def test_a_scope_that_was_not_walked_is_unknown(self):
        self.assertEqual(self.look({"core": "root-core"}), {"unknown": 2})
        self.assertEqual(self.record["payload"]["scopes"], ["core", "os"])
        self.assertEqual(self.look({"core": "root-core"}), {})
        self.assertEqual(self.look(), {"seen_again": 2})

    def test_complete_needs_every_known_scope(self):
        def complete(scopes, number):
            return Inventory(self.ledger, "small").advance(
                self.catalogue(scopes, number), day(number)
            )["payload"]["complete"]

        self.provider = Memory({"r": [], "q": []}, {})
        self.assertTrue(complete({"core": "r", "os": "q"}, 20))
        self.assertFalse(complete({"core": "r"}, 21))
        self.assertTrue(complete({"core": "r", "os": "q"}, 22))

    def test_one_folder_reached_under_two_names(self):
        names = [Item("f", "Papers", "folder"), Item("s", "connection test", "shortcut", target="f")]
        for order in (names, names[::-1]):
            for kind in ("file", "native"):
                with self.subTest(order=order[0].name, kind=kind):
                    export = Item("e", "e.txt", "file", export_of=("n", "1"))
                    inside = [Item("n", "n.txt", kind)]
                    self.provider = Memory({"r": [*order, export], "f": inside}, {"n": b"n", "e": b"e"})
                    found = self.catalogue({"core": "r"}, 9)
                    self.assertEqual(check_lineage(found["payload"]), [])
                    [row] = [row for row in found["payload"]["occurrences"] if row["object"] == "n"]
                    self.assertEqual(
                        (row["disposition"], row["access"], row["asset"]), ("transport", "not_requested", None)
                    )
                    self.assertEqual([asset["kind"] for asset in found["payload"]["assets"]], ["bytes"])

    def test_denied_content_keeps_the_last_known_asset(self):
        before = next(p for p in self.record["payload"]["places"] if p["place"] == "notes")
        self.provider.denied.add("notes")
        self.assertEqual(self.look(), {"inaccessible": 1})
        after = next(p for p in self.record["payload"]["places"] if p["place"] == "notes")
        self.assertEqual((after["state"], after["asset"]), ("inaccessible", before["asset"]))
        self.assertEqual(self.look(), {})
        self.provider.denied.clear()
        self.provider.contents["notes"] = b"swapped while nobody could look"
        self.assertEqual(self.look(), {"accessible_again": 1, "changed_without_revision": 1})

    def test_provider_revisions(self):
        self.edit("root-core", "doc-1", revision="8")
        self.assertEqual(self.look(), {"revised": 1})
        self.edit("root-os", "notes", revision="2")
        self.assertEqual(self.look(), {"revised_same_content": 1})
        self.provider.contents["notes"] = b"changed"
        self.assertEqual(self.look(), {"changed_without_revision": 1})
        self.edit("root-os", "link", target="notes")
        self.assertEqual(self.look(), {"retargeted": 1})
        self.edit("root-os", "notes", visibility="public")
        self.assertEqual(self.look(), {"visibility_changed": 2})
        self.edit("root-os", "notes", name="Answer Key.csv")
        self.assertEqual(self.look(), {"rerouted": 2})

    def test_a_restart_goes_on(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "inventory.sqlite"
            for number in (1, 2):
                ledger = Ledger(str(path))
                record = Inventory(ledger).advance(self.catalogue(number=number), day(number))
                ledger.close()
        self.assertEqual((record["envelope"]["revision"], record["payload"]["changes"]), (2, []))

    def test_only_a_sound_catalogue_is_taken_in(self):
        record = self.catalogue()
        body = copy(record["payload"])
        body["occurrences"].pop()
        broken = seal(
            kind="archive.catalogue", subject_id="synthetic:catalogue", purpose="indexing", actor=ACTOR,
            payload={**body, "assets": body["assets"][1:]}, policy_epoch=0, created_at=day(20),
        )
        self.refused("lineage_invalid", self.inventory.advance, broken, day(20))
        self.refused("wrong_record_kind", self.inventory.advance, self.record, day(20))
        edited = copy(record)
        edited["payload"]["gaps"] = []
        self.refused("digest_mismatch", self.inventory.advance, edited, day(20))


class Lineage(ContractTest):
    def setUp(self):
        self.catalogue = walk(example(), SCOPES, observed_at=day(1))

    def found(self, change):
        body = copy(self.catalogue)
        change(body, {row["place"]: row for row in body["occurrences"]})
        return {problem["code"] for problem in check_lineage(body)}

    def test_a_real_walk_is_sound(self):
        self.assertEqual(check_lineage(self.catalogue), [])

    def test_contradictions(self):
        other = "bytes:" + "0" * 64

        def pack(body):
            return next(asset for asset in body["assets"] if asset["members"])

        cases = {
            "asset_unknown": lambda body, at: at["notes"].update(asset=other),
            "asset_without_occurrence": lambda body, at: body["occurrences"].remove(at["notes"]),
            "asset_id_mismatch": lambda body, at: pack(body).update(digest="sha256:" + "0" * 64),
            "member_mismatch": lambda body, at: pack(body)["members"][0].update(asset=other),
            "occurrence_id_mismatch": lambda body, at: at["notes"].update(parent="elsewhere"),
            "id_repeated": lambda body, at: body["occurrences"].append(at["notes"]),
            "place_repeated": lambda body, at: body["occurrences"].append({**at["notes"], "revision": "9"}),
            "scope_unknown": lambda body, at: body.update(scopes=["core"]),
            "access_mismatch": lambda body, at: at["notes"].update(access="denied"),
            "revision_conflict": lambda body, at: at["pack-1"].update(asset=at["notes"]["asset"]),
            "export_mismatch": lambda body, at: at["pdf-1"]["export_of"].update(revision="5"),
            "export_gap_missing": lambda body, at: body.update(gaps=[]),
        }
        for code, change in cases.items():
            with self.subTest(code):
                self.assertIn(code, self.found(change))


class Counting(Memory):
    """Fails after some requests, and counts them."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pages, self.fail_after = [], None

    def page(self, container, token):
        if self.fail_after is not None and len(self.pages) >= self.fail_after:
            raise KeyboardInterrupt
        self.pages.append((container, token))
        return super().page(container, token)


class Resuming(ContractTest):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "journal.sqlite"
        source = example()
        self.provider = Counting(source.folders, source.contents)

    def journal(self, run="walk-1", provider=None):
        journal = Journal(provider or self.provider, self.path, run)
        self.addCleanup(journal.close)
        return journal

    def walk(self, provider):
        return walk(provider, SCOPES, observed_at=day(1))

    def test_an_interrupted_walk_ends_with_the_same_catalogue(self):
        expected = self.walk(example())
        total = 0
        for stop in range(1, 5):
            with self.subTest(stop=stop):
                self.path.unlink(missing_ok=True)
                self.provider.pages, self.provider.fail_after = [], stop
                first = self.journal()
                with self.assertRaises(KeyboardInterrupt):
                    self.walk(first)
                # Without a catalogue there is no receipt, and one from elsewhere does not fit.
                self.refused("catalogue_mismatch", first.receipt, expected)
                first.close()
                self.provider.fail_after = None
                self.assertEqual(self.walk(self.journal()), expected)
                self.assertEqual(len(set(self.provider.pages)), len(self.provider.pages))
                total = len(self.provider.pages)
        self.provider.pages.clear()
        self.assertEqual(self.walk(self.journal()), expected)
        self.assertEqual((self.provider.pages, total), ([], 5))

    def test_receipt_of_a_complete_walk(self):
        journal = self.journal()
        receipt = journal.receipt(self.walk(journal))
        validate(receipt, "archive/listing-1.0.0.json")
        self.assertTrue(receipt["complete"])
        self.assertEqual(
            {row["container"]: (row["pages"], row["items"]) for row in receipt["folders"]},
            {"root-core": (2, 4), "sub": (2, 3), "root-os": (1, 2)},
        )

    def test_every_incomplete_listing_is_named(self):
        def flagged(container, token):
            return replace(example().page(container, token), complete=False)

        def endless(container, token):
            return Page((), "again")

        def shifting(container, token):
            return replace(example().page(container, None if token is None else "1"),
                           next_token="1" if token is None else None)

        def reason(change):
            self.path.unlink(missing_ok=True)
            self.provider = Counting(example().folders, example().contents)
            change()
            journal = self.journal()
            receipt = journal.receipt(self.walk(journal))
            self.assertFalse(receipt["complete"])
            return {row["container"]: row["reason"] for row in receipt["folders"]}["root-core"]

        self.assertEqual(reason(lambda: self.provider.lost.add("root-core")), "token_expired")
        self.assertEqual(reason(lambda: self.provider.denied.add("root-core")), "access_denied")
        self.assertEqual(reason(lambda: setattr(self.provider, "page", flagged)), "provider_incomplete")
        self.assertEqual(reason(lambda: setattr(self.provider, "page", endless)), "listing_unfinished")
        self.assertEqual(reason(lambda: setattr(self.provider, "page", shifting)), "item_repeated")

    def test_a_failure_is_asked_again(self):
        self.provider.lost.add("root-core")
        journal = self.journal()
        self.assertTrue(self.walk(journal)["gaps"])
        self.provider.lost.clear()
        catalogue = self.walk(journal)
        self.assertEqual(catalogue, self.walk(example()))
        self.assertTrue(journal.receipt(catalogue)["complete"])

    def test_a_receipt_needs_the_catalogue_of_the_same_walk(self):
        earlier = self.walk(example())
        folder = Item("new", "New", "folder")
        self.provider.folders["root-os"].append(folder)
        self.provider.folders["new"] = []
        journal = self.journal()
        for container in ("root-core", "sub", "root-os"):
            token = journal.page(container, None).next_token
            while token:
                token = journal.page(container, token).next_token
        self.assertFalse(journal.receipt(earlier)["complete"])  # The new folder was never listed.
        self.assertTrue(journal.receipt(self.walk(journal))["complete"])

        self.path.unlink()
        self.provider.folders["root-os"][-1] = replace(folder, kind="file")
        self.provider.contents["new"] = b"new"
        journal = self.journal()
        self.walk(journal)
        self.refused("catalogue_mismatch", journal.receipt, earlier)

    def test_a_folder_that_was_never_listed_is_not_complete(self):
        self.provider.folders["sub"].append(Item("held", "Held-out answers", "folder"))
        self.provider.folders["held"] = []
        journal = self.journal()
        receipt = journal.receipt(self.walk(journal))
        self.assertFalse(receipt["complete"])
        self.assertTrue(all(folder["complete"] for folder in receipt["folders"]))

    def test_one_file_belongs_to_one_walk(self):
        self.journal().close()
        self.refused("run_mismatch", self.journal, "walk-2")
        other = example()
        other.name = "other"
        self.refused("run_mismatch", self.journal, "walk-1", other)

    def test_a_damaged_journal_is_refused(self):
        journal = self.journal()
        self.walk(journal)
        journal.close()
        db = sqlite3.connect(self.path)
        db.execute("UPDATE pages SET body = CAST(replace(CAST(body AS TEXT), 'Plan', 'Plot') AS BLOB)")
        db.commit()
        db.close()
        with self.assertRaisesRegex(ContractError, "journal_corrupt"):
            self.journal().page("root-core", None)
        self.path.write_bytes(b"not a database, and long enough to be read as one" * 30)
        self.refused("journal_corrupt", self.journal)

    def test_an_empty_token_is_not_the_first_page(self):
        rows = {None: Page((Item("a", "a", "file"),), ""), "": Page((Item("b", "b", "file"),))}
        self.provider.page = lambda container, token: rows[token]
        journal = self.journal()
        for token in (None, "", None, ""):
            self.assertEqual(journal.page("x", token), rows[token])


class Paths(ContractTest):
    def test_the_shared_path_rule_applies(self):
        for names in (("a", "a/b"), ("ﬁle", "file"), ("e\u0301", "\u00e9"), ("a ",), ("con\u202etxt",)):
            with self.subTest(names=names):
                self.refused("ambiguous_path", read_members, zipped(dict.fromkeys(names, b"")))
        self.assertEqual(len(read_members(PACK)), 3)
