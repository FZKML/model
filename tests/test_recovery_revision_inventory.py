"""Synthetic submission reconciliation, package verification and replay (#3)."""

from dataclasses import replace

from fzkml_common import canonical, sha256
from recovery import (History, Revision, Submission, Supersession, compare_files, compare_tables,
                      read_batch, read_sidecar, reconcile_agents, source_report)
from recovery.batches import Row, batch_digest
from support import ContractTest

NS = "synthetic-research"
AGENT = "Agent 03"
FIRST = Revision(NS, AGENT, "r1")
SECOND = Revision(NS, AGENT, "r2")
THIRD = Revision(NS, AGENT, "r3")
ONE, TWO, THREE = (sha256(name) for name in (b"first", b"second", b"third"))


def note(key, digest):
    return Submission(key.namespace, key.agent, key.revision, digest)


def states(result):
    return {(row["namespace"], row["agent"], row["revision"]): row["state"] for row in result["revision_inventory"]}


class RevisionInventory(ContractTest):
    def test_only_exact_submitted_bytes_support_a_declared_supersession(self):
        link = Supersession(FIRST, ONE, SECOND, TWO)
        originals = [note(FIRST, ONE), note(SECOND, TWO)]
        report = reconcile_agents(originals, expected=[FIRST, SECOND, THIRD], supersessions=[link])
        self.assertEqual(list(states(report).values()), ["superseded", "present", "missing"])
        self.assertEqual(report, reconcile_agents(reversed(originals), expected=[THIRD, SECOND, FIRST], supersessions=[link]))
        self.assertEqual(report["agents"][0]["wave_status"], "not_stated")
        self.assertEqual(report["revision_inventory"][0]["superseded_by"], "r2")

    def test_wrong_digest_fork_cycle_and_foreign_namespace_remain_open(self):
        originals = [note(FIRST, ONE), note(SECOND, TWO), note(THIRD, THREE)]
        first = Supersession(FIRST, ONE, SECOND, TWO)
        for extra, code in (
            (Supersession(FIRST, ONE, SECOND, THREE), "supersession_unresolved"),
            (Supersession(FIRST, ONE, THIRD, THREE), "supersession_conflict"),
            (Supersession(SECOND, TWO, FIRST, ONE), "supersession_cycle"),
        ):
            with self.subTest(code=code):
                found = reconcile_agents(originals, supersessions=[first, extra])
                self.assertIn(code, {item["code"] for item in found["questions"]})
                self.assertNotIn("superseded", states(found).values())
        foreign = Revision("synthetic-foreign", AGENT, "r2")
        found = reconcile_agents([*originals, note(foreign, TWO)], supersessions=[Supersession(FIRST, ONE, foreign, TWO)])
        self.assertIn("supersession_cross_agent", {item["code"] for item in found["questions"]})
        self.assertNotIn("superseded", states(found).values())

    def test_conflicting_submission_does_not_make_another_preferred(self):
        originals = [note(FIRST, ONE), note(FIRST, THREE), note(SECOND, TWO)]
        report = reconcile_agents(originals, supersessions=[Supersession(FIRST, ONE, SECOND, TWO)])
        self.assertEqual(list(states(report).values()), ["contested", "unresolved"])
        self.assertIn("revision_conflict", {item["code"] for item in report["questions"]})

    def test_a_matching_non_digest_cannot_support_supersession(self):
        originals = [note(FIRST, "unverified label"), note(SECOND, TWO)]
        report = reconcile_agents(originals, supersessions=[Supersession(FIRST, "unverified label", SECOND, TWO)])
        self.assertIn("supersession_unresolved", {item["code"] for item in report["questions"]})
        self.assertNotIn("superseded", states(report).values())

    def test_eighteen_checksums_and_nine_table_pairs_replay_258_invented_rows(self):
        fixtures = {f"table-{table:02}": ("key", [{"key": str(index), "value": f"invented-{table}-{index}"}
                      for index in range(25 if table < 8 else 58)]) for table in range(9)}
        files = {f"{name}-{kind}.json": canonical(rows) for name, (_, rows) in fixtures.items() for kind in ("original", "staged")}
        parsed = read_sidecar("\n".join(f"{sha256(content)[7:]}  {name}" for name, content in files.items()))
        self.assertEqual(compare_files(parsed, files, files.__getitem__, expected=18)["status"], "verified")
        counts = {name: len(rows) for name, (_, rows) in fixtures.items()}
        batch = read_batch(NS, fixtures, expected=counts)
        staged = read_batch(NS, {name: (key, reversed(rows)) for name, (key, rows) in fixtures.items()}, expected=counts)
        paired = compare_tables(batch, staged, expected=9)
        self.assertEqual((paired["status"], paired["matched_rows"]), ("verified", 258))
        package = sha256(b"synthetic-only package")
        history = History()
        self.assertEqual(history.absorb(batch, package=package)["new"], 258)
        before = history.save()
        self.assertEqual(history.absorb(staged, package=package)["new"], 0)
        self.assertEqual(history.save(), before)
        self.refused("batch_mismatch", history.absorb, replace(batch, digest=ONE), package=package)
        self.assertEqual(history.save(), before)
        unavailable = source_report(history, counts, [package], {package: "not_checked"})
        self.assertEqual((unavailable["status"], unavailable["rows"]["checkable_now"]), ("gaps", 0))

    def test_self_consistent_batch_cannot_insert_invalid_provenance(self):
        batch = read_batch(NS, {"notes": ("key", [{"key": "first"}])})
        history = History()
        for namespace, rows in ((NS, (Row("first", "unverified"),)), (" ", batch.tables["notes"])):
            with self.subTest(namespace=namespace):
                forged = {"notes": rows}
                candidate = replace(batch, namespace=namespace, tables=forged, digest=batch_digest(namespace, forged))
                self.refused("batch_mismatch", history.absorb, candidate, package=ONE)
        self.refused("invalid_digest", history.absorb, batch, package="unknown source")
        self.assertEqual(history.save(), History().save())
