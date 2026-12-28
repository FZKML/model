"""What the archive still holds, from its inventory (#7)."""

from dataclasses import replace
from datetime import timedelta

from archive_support import PACK, Memory, zipped
from support import ACTOR, ContractTest, note

from archive import Inventory, Item, duplicates, holdings, walk
from fzkml_common import Ledger, seal, sha256

NOTES, PACKED, NEVER = sha256(b"notes"), sha256(PACK), sha256(b"never seen")


def day(number: int) -> str:
    return f"2030-01-{number:02}T00:00:00Z"


class Look(ContractTest):
    """A folder with one pack twice and one note, and nothing out of sight."""

    def setUp(self):
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)
        self.inventory, self.day = Inventory(self.ledger), 0
        self.provider = Memory({"root": [
            Item("one", "pack.zip", "file", media_type="application/zip"), Item("two", "again.zip", "file", media_type="application/zip"),
            Item("notes", "notes.txt", "file"), Item("link", "short", "shortcut", target="notes"),
        ]}, {"one": PACK, "two": PACK, "notes": b"notes"})
        self.rows = self.provider.folders["root"]
        self.look()

    def look(self):
        self.day += 1
        self.catalogue = seal(
            kind="archive.catalogue", subject_id="synthetic:catalogue", purpose="indexing", actor=ACTOR, policy_epoch=0,
            payload=walk(self.provider, {"core": "root"}, observed_at=day(self.day)), created_at=day(self.day),
        )
        self.record = self.inventory.advance(self.catalogue, day(self.day))

    def state(self, digest=NOTES, now=None, **more):
        return holdings(self.record, [digest], now or day(self.day), **more)[digest]


class Holdings(Look):
    def test_there_and_never_there(self):
        self.assertEqual(holdings(self.record, [NOTES, PACKED, NEVER], day(1)), {NOTES: "present", PACKED: "present", NEVER: "missing"})

    def test_removed_and_returned(self):
        gone = self.rows[2:]
        del self.rows[2:]
        self.look()
        self.assertEqual(self.state(), "missing")
        self.rows += gone
        self.look()
        self.assertEqual(self.state(), "present")

    def test_one_of_two_copies_is_enough(self):
        self.provider.denied.add("one")
        self.look()
        self.assertEqual(self.state(PACKED), "present")
        self.provider.denied.add("two")
        self.look()
        self.assertEqual(self.state(PACKED), "unreadable")

    def test_out_of_sight_is_not_missing(self):
        self.provider.denied.add("root")
        self.look()
        self.assertEqual({self.state(), self.state(NEVER)}, {"not_checked"})

    def test_a_gap_elsewhere_keeps_the_question_open(self):
        self.provider.denied.add("one")
        self.look()
        self.assertEqual((self.state(), self.state(NEVER)), ("present", "not_checked"))

    def test_content_in_doubt(self):
        self.rows[2] = replace(self.rows[2], revision="2", declared_digest=NEVER)
        self.look()
        self.assertEqual(self.state(), "changed")
        del self.rows[2:]
        self.look()
        self.assertEqual(self.state(), "missing")

    def test_an_old_look_knows_nothing(self):
        self.assertEqual(self.state(now=day(8)), "present")
        self.assertEqual({self.state(digest, "2030-01-08T00:00:01Z") for digest in (NOTES, NEVER)}, {"not_checked"})
        self.assertEqual(self.state(now=day(3), max_age=timedelta(days=1)), "not_checked")
        self.refused("inventory_from_the_future", holdings, self.record, [NOTES], "2029-12-31T00:00:00Z")

    def test_wrong_records(self):
        self.refused("wrong_record_kind", holdings, self.catalogue, [], day(1))
        self.refused("wrong_record_kind", duplicates, note())


class Duplicates(Look):
    def test_copies_and_members(self):
        found = duplicates(self.catalogue)
        pack, notes = (f"bytes:{digest[7:]}" for digest in (PACKED, NOTES))
        self.assertEqual(found, {
            pack: {"objects": ["memory:one", "memory:two"], "inside": []},
            notes: {"objects": ["memory:notes"], "inside": [pack]},  # The shortcut is not a copy.
        })

    def test_a_member_of_two_archives(self):
        self.provider.contents["two"] = zipped({"other.csv": b"id\n1\n"})
        self.look()
        shared = duplicates(self.catalogue)[f"bytes:{sha256(b'id' + bytes([10]) + b'1' + bytes([10]))[7:]}"]
        self.assertEqual((shared["objects"], len(shared["inside"])), ([], 2))

    def test_a_native_document_is_never_a_duplicate(self):
        self.rows[:] = [Item("doc", "Plan", "native"), Item("again", "Plan", "shortcut", target="doc")]
        self.look()
        self.assertEqual(duplicates(self.catalogue), {})
