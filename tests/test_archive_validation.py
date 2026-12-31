"""Synthetic archive admission, corruption and revision reconciliation (#7)."""

from unittest.mock import patch

from archive import ArchiveUse, Inventory, Item, holdings, summary, walk
from archive_support import Memory, PACK
from fzkml_common import ContractError, Ledger, seal, sha256
from support import ACTOR, NOW, ContractTest

ZIP = "application/zip"
SCOPES = {"synthetic_core": "synthetic-root"}
ROOT = SCOPES["synthetic_core"]


def catalogue(provider, **changes):
    return walk(provider, SCOPES, observed_at=NOW, **changes)


def seal_catalogue(value):
    return seal(kind="archive.catalogue", subject_id="synthetic:archive", payload=value, purpose="indexing",
                actor=ACTOR, policy_epoch=0, created_at=NOW)


class ArchiveValidation(ContractTest):
    def test_denied_metadata_and_read_do_not_touch_target_bytes(self):
        shortcut = Item("link", "notes", "shortcut", target="inaccessible")
        external = Item("file", "visible.zip", "file", media_type=ZIP)
        inaccessible = Item("inaccessible", "synthetic metadata", "file")
        provider = Memory({ROOT: [shortcut, external], "out-of-scope": [inaccessible]}, {"file": PACK, "inaccessible": b"invented"})

        def allowed(use: ArchiveUse):
            return use.object != "inaccessible" and use.operation != "read"

        with patch.object(provider, "item", wraps=provider.item) as metadata:
            record = catalogue(provider, authorize=allowed)
        metadata.assert_called_once_with(ROOT)
        self.assertEqual(provider.reads, [])
        self.assertEqual({gap["code"] for gap in record["gaps"]}, {"access_denied"})
        self.assertEqual(record["occurrences"][0]["disposition"], "pending")

    def test_checksum_or_archive_inspection_denial_never_opens_members(self):
        provider = Memory({ROOT: [Item("file", "one.zip", "file", media_type=ZIP)]}, {"file": PACK})
        guard = lambda use: use.operation != "inspect_archive"
        with patch("archive.catalogue.read_members", side_effect=AssertionError("unapproved inspection")):
            denied = catalogue(provider, authorize=guard)
            provider.folders[ROOT] = [Item("file", "one.zip", "file", media_type=ZIP, declared_digest=sha256(b"different"))]
            changed = catalogue(provider)
        self.assertEqual(denied["occurrences"][0]["disposition"], "pending")
        self.assertEqual(changed["occurrences"][0]["disposition"], "quarantined")
        self.assertEqual(denied["gaps"][0]["code"], "archive_inspection_denied")
        self.assertIsNone(changed["assets"][0]["members"])

    def test_corrupt_content_is_one_asset_with_two_quarantined_places(self):
        broken = b"synthetic archive is unreadable"
        provider = Memory({ROOT: [Item(name, name, "file", media_type=ZIP) for name in ("one.zip", "two.zip")]},
                          {"one.zip": broken, "two.zip": broken})
        value = catalogue(provider)
        self.assertEqual(len(value["assets"]), 1)
        self.assertEqual([row["disposition"] for row in value["occurrences"]], ["quarantined"] * 2)
        self.assertEqual({gap["code"] for gap in value["gaps"]}, {"archive_unreadable"})
        self.assertEqual(len(value["gaps"]), 2)
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        inventory = Inventory(ledger).advance(seal_catalogue(value), NOW)
        self.assertEqual(holdings(inventory, [sha256(broken)], NOW), {sha256(broken): "changed"})

    def test_native_revision_ambiguity_is_not_resolved_by_page_order(self):
        provider = Memory({ROOT: [Item("native", "native", "native", revision="2"), Item("folder", "folder", "folder"),
                                  Item("export", "export", "file", export_of=("native", "2"))],
                           "folder": [Item("native", "native", "native", revision="1")]}, {"export": b"synthetic export"})
        first = catalogue(provider)
        provider.folders[ROOT].reverse()
        self.assertEqual(first, catalogue(provider))
        self.assertEqual({gap["code"] for gap in first["gaps"]}, {"ambiguous_export_source"})
        row = next(item for item in first["occurrences"] if item["object"] == "export")
        self.assertEqual(row["disposition"], "pending")

    def test_provider_failure_label_cannot_enter_public_counts(self):
        provider = Memory({ROOT: [Item("file", "one", "file")]}, {})

        def unreadable(*_):
            raise ContractError("synthetic-sensitive-provider-id")

        provider.read = unreadable
        value = catalogue(provider)
        self.assertEqual(summary(value)["gaps"], [{"code": "provider_error", "count": 1}])

    def test_revocation_during_provider_call_discards_unreturned_data(self):
        for operation, method in (("listing", "page"), ("read", "read")):
            with self.subTest(operation=operation):
                provider = Memory({ROOT: [Item("file", "one.zip", "file", media_type=ZIP)]}, {"file": PACK})
                original = getattr(provider, method)
                active = True

                def revoke(*args):
                    nonlocal active
                    result = original(*args)
                    active = False
                    return result

                with patch.object(provider, method, side_effect=revoke):
                    record = catalogue(provider, authorize=lambda use: use.operation != operation or active)
                self.assertEqual(record["assets"], [])
                self.assertEqual(record["gaps"][0]["code"], "access_denied")
                if operation == "listing":
                    self.assertEqual(provider.reads, [])

    def test_drive_exports_require_exact_native_revision_in_the_same_scope(self):
        for media, name, revision in (
            ("application/vnd.google-apps.document", "research notes", "r1"),
            ("application/vnd.google-apps.spreadsheet", "research matrix", "r2"),
            ("application/vnd.google-apps.document", "technical report", "r3"),
            ("application/json", "research manifest", "r4"),
        ):
            with self.subTest(name=name):
                native = Item("native", name, "native", media_type=media, revision=revision)
                exported = Item("export", "rendition.pdf", "file", export_of=("native", revision), media_type="application/pdf")
                provider = Memory({ROOT: [exported], "other": [native]}, {"export": b"invented export"})
                scopes = {**SCOPES, "synthetic_secondary": "other"}
                separate = walk(provider, scopes, observed_at=NOW)
                row = next(item for item in separate["occurrences"] if item["object"] == "export")
                self.assertEqual(row["disposition"], "pending")
                self.assertEqual(separate["gaps"][0]["code"], "export_source_not_seen")
                provider.folders[ROOT].append(native)
                pinned = catalogue(provider)
                self.assertEqual(pinned["gaps"], [])
                self.assertEqual({row["disposition"] for row in pinned["occurrences"]}, {"catalogued"})
