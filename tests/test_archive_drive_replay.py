"""Recorded Drive v3 projections through the offline catalogue."""

from unittest.mock import patch

from archive import Inventory, Page, rehearse_drive, summary, walk
from archive_support import Memory
from fzkml_common import Ledger, seal, sha256
from support import ACTOR, NOW, ContractTest

ROOT, FILE, COPY, NATIVE = (f"synthetic:{name}" for name in ("root", "file", "copy", "native"))
MIME = "application/vnd.google-apps."
BODY = b"invented research bytes"


def item(key, mime="application/octet-stream", **changes):
    return {
        "id": key, "name": key, "mimeType": mime, "version": "1", "parents": [ROOT],
        "modifiedTime": "2030-01-01T00:00:00.000Z",
        **changes,
    }


class DriveReplay(ContractTest):
    def setUp(self):
        self.files = [item(FILE, sha256Checksum=sha256(BODY)[7:]), item(COPY), item(NATIVE, MIME + "document")]
        self.listings = {(ROOT, None): {"files": self.files[:1], "nextPageToken": "more"},
                         (ROOT, "more"): {"files": self.files[1:]}}
        self.blobs = {(FILE, "1"): BODY, (COPY, "1"): BODY}

    def rehearse(self, authorize=lambda _: True, now=NOW):
        return rehearse_drive({"research": ROOT}, metadata={ROOT: item(ROOT, MIME + "folder")},
                              listings=self.listings, blobs=self.blobs, authorize=authorize, observed_at=now)

    def inventory(self, report, now):
        return seal(kind="archive.catalogue", subject_id="synthetic:archive", payload=report, purpose="indexing",
                    actor=ACTOR, policy_epoch=0, created_at=now)

    def test_duplicates_and_native_revisions_advance_the_existing_inventory(self):
        requests = []
        first = self.rehearse(lambda use: requests.append(use) or True)
        self.assertEqual(len(first["occurrences"]), 3)
        self.assertEqual(len(first["assets"]), 2)
        self.assertEqual(first["gaps"], [])
        self.assertEqual({(use.object, use.revision) for use in requests if use.operation == "read"},
                         {(FILE, "1"), (COPY, "1")})
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        history = Inventory(ledger)
        initial = self.inventory(first, NOW)
        self.assertEqual(history.advance(initial, NOW), history.advance(initial, NOW))
        self.files[-1]["version"] = "2"
        later = "2030-01-03T00:00:00Z"
        advanced = history.advance(self.inventory(self.rehearse(now=later), later), later)
        self.assertEqual([changed["code"] for changed in advanced["payload"]["changes"]], ["revised"])

    def test_incomplete_or_repeated_pages_and_missing_revision_stay_visible(self):
        self.listings[ROOT, "more"]["files"].append(self.files[0])
        self.files[0]["version"] = "2"
        report = self.rehearse()
        self.assertEqual({row["code"] for row in report["gaps"]}, {"pagination_lost", "not_found"})
        self.assertNotIn(FILE, repr(summary(report)))
        self.listings.pop((ROOT, "more"))
        self.assertIn("page_unreadable", {gap["code"] for gap in self.rehearse()["gaps"]})

    def test_no_read_on_denial_and_no_projection_from_another_parent(self):
        class NoContent(dict):
            def get(self, *_):
                raise AssertionError("denied content was requested")

        self.blobs = NoContent()
        denied = self.rehearse(lambda use: use.operation != "read")
        self.assertEqual({gap["code"] for gap in denied["gaps"]}, {"access_denied"})
        self.files[0]["parents"] = ["synthetic:outside"]
        report = self.rehearse()
        self.assertEqual(report["occurrences"], [])
        self.assertEqual(report["gaps"][0]["code"], "provider_error")
        self.refused("access_denied", self.rehearse, None)

    def test_distinct_empty_page_tokens_cannot_extend_a_walk_without_bound(self):
        provider = Memory({ROOT: []}, {})
        requests = []

        def page(container, token):
            requests.append((container, token))
            return Page((), str(len(requests)))

        provider.page = page
        with patch("archive.catalogue.MAX_VISITS", 4):
            result = walk(provider, {"research": ROOT}, observed_at=NOW)
        self.assertEqual(len(requests), 3)
        self.assertEqual(result["gaps"][0]["code"], "walk_limit")
