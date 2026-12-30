"""Synthetic membership coverage, lineage and train/holdout leakage."""

from dataclasses import replace
from random import Random

from experiments import analyse, check_claim, problems, seal_card
from experiments.overlap import Alias, CellSnapshot, Member, Membership, alias_digest, assess, member_digest
from fzkml_common import canonical, payload_digest, seal, sha256, verify
from support import ACTOR, NOW, ContractTest, copy, digest
import toy_experiments as toy


EXPIRY = "2030-01-03T00:00:00Z"


def token(value: str) -> str:
    return sha256(value.encode())


def fixture(*, populations=None, size=10, small=False):
    item = toy.registration()
    item["population"].update(sites=list(toy.SITES), missing_sites=[])
    if small:
        item["cells"] = [item["cells"][0], item["cells"][-1]]
    snapshots, aliases = [], []
    for number, cell in enumerate(item["cells"]):
        members = []
        window = item["population"]["time"][cell["split"]]
        people = populations[number] if populations is not None else [f"{number}/{j}" for j in range(size)]
        for index, person in enumerate(people):
            tag = f"{number}/{index}"
            local = token(f"local-{tag}")
            aliases.append(Alias(cell["site"], local, token(f"person-{person}")))
            members.append(Member(token(f"row-{tag}"), local, token(f"root-{tag}"), window["from"]))
        snapshots.append(CellSnapshot(cell["id"], cell["site"], cell["split"], digest("1"), digest("2"),
                                      (window["from"], window["until"]), tuple(members)))
    ledger = Membership(tuple(snapshots), tuple(aliases), NOW, EXPIRY)
    return bind(item, ledger)


def bind(item, ledger):
    for cell, snapshot in zip(item["cells"], ledger.cells, strict=True):
        cell.update(records=len(snapshot.members), members=member_digest(snapshot.members))
    item.update(schema_version="1.1.0", membership={"revision": digest("1"), "preprocessing": digest("2"),
                                                   "alias_map": alias_digest(ledger.aliases)})
    return item, ledger


def change_member(ledger, index, **changes):
    snapshots = list(ledger.cells)
    snapshot = snapshots[index]
    snapshots[index] = replace(snapshot, members=(replace(snapshot.members[0], **changes), *snapshot.members[1:]))
    return replace(ledger, cells=tuple(snapshots))


class Overlap(ContractTest):
    def assess(self, item, ledger, at=NOW):
        return verify(assess(item, ledger, at=at))["payload"]

    def test_partial_and_identical_cross_site_aliases(self):
        for populations in (("AB", "BC"), ("AB", "AB")):
            with self.subTest(populations=populations):
                item, ledger = fixture(populations=populations, small=True)
                self.assertNotEqual(item["cells"][0]["members"], item["cells"][1]["members"])
                self.assertNotEqual(ledger.cells[0].site, ledger.cells[1].site)
                report = self.assess(item, ledger)
                self.assertEqual((report["status"], report["reasons"]), ("OVERLAP", ["shared_member"]))

    def test_derived_duplicates_are_detected_and_lineage_must_be_consistent(self):
        item, ledger = fixture(populations=("AA", "BC"), small=True)
        origin, derived = ledger.cells[0].members
        ledger = change_member(ledger, 0, root=derived.root)
        item, ledger = bind(item, ledger)
        self.assertNotEqual(origin.row, derived.row)
        self.assertEqual(self.assess(item, ledger)["status"], "DUPLICATE")
        ledger = change_member(ledger, -1, root=derived.root)
        item, ledger = bind(item, ledger)
        report = self.assess(item, ledger)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertIn("shared_source", report["reasons"])
        self.assertIn("lineage_conflict", report["reasons"])
        item, original = fixture(populations=("AB", "BC"), small=True)
        crossed = change_member(original, -1, root=original.cells[0].members[1].root)
        item, crossed = bind(item, crossed)
        self.assertEqual(self.assess(item, crossed)["reasons"], ["shared_member", "shared_source"])

    def test_partial_records_never_infer_the_remaining_identities(self):
        item, ledger = fixture(small=True)
        for source, code in (
            (None, "coverage_missing"), (replace(ledger, cells=ledger.cells[:-1]), "coverage_missing"),
            (replace(ledger, aliases=ledger.aliases[1:]), "identity_unresolved"),
            (replace(ledger, aliases=(*ledger.aliases, replace(ledger.aliases[0], person=token("conflict")))), "alias_conflict"),
            (replace(ledger, cells=(replace(ledger.cells[0], revision=digest("a")), ledger.cells[1])), "snapshot_revision_mismatch"),
            (replace(ledger, cells=(replace(ledger.cells[0], preprocessing=digest("a")), ledger.cells[1])), "snapshot_revision_mismatch"),
            (replace(ledger, withdrawn=True), "membership_withdrawn"),
        ):
            with self.subTest(code=code):
                report = self.assess(item, source)
                self.assertEqual(report["status"], "UNKNOWN")
                self.assertIn(code, report["reasons"])

    def test_half_open_windows_revisions_and_expiry(self):
        item, ledger = fixture(small=True)
        original = self.assess(item, ledger)
        self.assertEqual(original["status"], "DISJOINT")
        self.assertEqual(self.assess(item, ledger, EXPIRY)["reasons"], ["membership_not_current"])
        late = change_member(ledger, 0, observed_at=ledger.cells[0].window[1])
        item, late = bind(item, late)
        self.assertEqual(self.assess(item, late)["reasons"], ["member_outside_window"])
        item["population"]["time"]["train"]["from"] = "2029-01-02T00:00:00Z"
        self.assertEqual(self.assess(item, ledger)["status"], "UNKNOWN")

    def test_an_explicitly_missing_site_means_unknown_coverage(self):
        item, ledger = fixture()
        item["population"]["sites"].append("site-missing")
        item["population"]["missing_sites"] = [{"site": "site-missing", "reason": "no_records"}]
        self.assertEqual(self.assess(item, ledger)["reasons"], ["coverage_missing"])

    def test_stale_data_different_bytes_and_withdrawal_block_positive_claims(self):
        item, ledger = fixture()
        runs = toy.runs(item)
        found = analyse(item, runs, at=NOW, membership=ledger)
        self.assertEqual(found["finding"], "supported")
        claim = {"schema_version": "1.0.0", "card": payload_digest(found), "text": "The synthetic arm did better.",
                 "endpoint": "error", "direction": "better", "sites": list(toy.SITES), "subgroups": [],
                 "time": item["population"]["time"]["test"], "about": "this_synthetic_population"}
        self.assertEqual(check_claim(claim, found, item, membership=ledger, at=NOW), [])
        self.assertEqual(check_claim(claim, found, item), ["membership_unassessed"])
        self.assertEqual(check_claim(claim, found, item, membership=ledger, at=EXPIRY), ["membership_not_current"])
        self.assertEqual(check_claim(claim, found, item, membership=replace(ledger, withdrawn=True), at=NOW),
                         ["membership_not_current"])
        withdrawal = {"schema_version": "1.0.0", "kind": "registration", "reason": "withdrawn", "at": NOW,
                      "subject": payload_digest(item)}
        self.assertEqual(check_claim(claim, found, item, membership=ledger, at=NOW, withdrawals=[withdrawal]),
                         ["registration_withdrawn"])
        successor = copy(item)
        successor["supersedes"] = payload_digest(item)
        self.assertEqual(check_claim(claim, found, item, membership=ledger, at=NOW, successor=successor),
                         ["registration_superseded"])
        self.assertIn("membership_unassessed", problems(item, membership=None, at=NOW))
        self.assertEqual(analyse(item, runs, at=NOW)["finding"], "incomplete")
        for gain, expected in ((1, "not_shown"), (-20, "worse")):
            self.assertEqual(analyse(item, toy.runs(item, gain), at=NOW)["finding"], expected)
        first = next(link for link in ledger.aliases if link.local_identity == ledger.cells[0].members[0].local_identity)
        target = ledger.cells[6].members[0].local_identity
        aliased = replace(ledger, aliases=tuple(replace(link, person=first.person) if link.local_identity == target else link
                                               for link in ledger.aliases))
        item, aliased = bind(item, aliased)
        found = analyse(item, toy.runs(item, 100), at=NOW, membership=aliased)
        self.assertEqual((found["finding"], found["membership"]["status"]), ("none", "OVERLAP"))
        overlapped = change_member(ledger, 6, root=ledger.cells[0].members[0].root)
        item, overlapped = bind(item, overlapped)
        # Even with favourable endpoints, unresolved lineage and a shared origin cannot support a gain.
        found = analyse(item, toy.runs(item, 100), at=NOW, membership=overlapped)
        self.assertNotEqual(found["finding"], "supported")
        self.assertIn("shared_source", found["problems"])

    def test_stored_records_keep_canaries_out_and_pin_evidence(self):
        item, ledger = fixture()
        def envelope(kind, value, subject):
            return seal(kind=f"experiment.{kind}", payload=value, subject_id=subject, actor=ACTOR, purpose="synthetic_test",
                        created_at=NOW, policy_epoch=0)
        result = seal_card(
            envelope("registration", item, "synthetic:registration"),
            [envelope("run", value, f"synthetic:{index}") for index, value in enumerate(toy.runs(item))],
            actor=ACTOR, created_at=NOW, membership=ledger,
        )
        verify(result)
        report = assess(item, ledger, at=NOW)
        self.assertEqual(result["payload"]["membership"]["evidence"], report["envelope"]["digest"])
        self.assertIn(report["envelope"]["digest"], {entry["digest"] for entry in result["envelope"]["inputs"]})
        corrupted = change_member(ledger, 0, row="test-canary-private-member")
        report_bytes = canonical(assess(item, corrupted, at=NOW))
        text = canonical(result) + report_bytes
        for canary in (b"test-canary-private-member", ledger.aliases[0].person.encode(), ledger.aliases[0].local_identity.encode(),
                       ledger.cells[0].members[0].row.encode(), ledger.cells[0].members[0].root.encode()):
            self.assertNotIn(canary, text)
        self.assertFalse(report["payload"]["authorizes_use"])

    def test_brute_force_oracle_for_1000_seeded_partitions(self):
        rng = Random(241)
        for case in range(1000):
            rows = [[rng.randrange(16) for _ in range(rng.randrange(1, 8))] for _ in range(2)]
            expected = "OVERLAP" if any(left == right for left in rows[0] for right in rows[1]) else "DISJOINT"
            item, ledger = fixture(populations=rows, small=True)
            self.assertEqual(self.assess(item, ledger)["status"], expected, case)
