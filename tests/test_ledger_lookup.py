"""Indexed lookups give exactly what the scan gave, also in an older or damaged database (#164)."""

import json
import multiprocessing
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fzkml_common import Ledger, Record
from fzkml_common.ledger import _EQUAL, _INDEXED
from policy_measure import drop_indexes
from rights_reference import OLD_FIND, scan
from rights_support import RightsWorld
from source_support import git, repository, subject
from support import ContractTest

GRANT, IDENTITY, OCCURRENCE = "rights.grant", "source.identity", "source.occurrence"


def indexes(db: sqlite3.Connection) -> set[str]:
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")}


def _open(path: Path, results: Any) -> None:
    ledger = Ledger(path)
    results.put(sorted(indexes(ledger.db)))
    ledger.close()


class Lookup(ContractTest):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "rights.db"
        self.world = RightsWorld(store=str(self.path))
        self.addCleanup(self.world.close)
        self.ledger = self.world.store.records
        self.names = {name for name, _ in _INDEXED.values()}

    def fill(self, seed: int = 1, count: int = 12) -> list[Record]:
        """Repositories, files, grants, narrowed and withdrawn ones, in a random order."""
        choose, files, grants = random.Random(seed), [], []
        repositories = [repository(number=str(seed * 100 + item)) for item in range(2)]
        for item in repositories:
            self.world.add(item)
        for number in range(count):
            files.append(self.world.add(git("blob", b"%d %d" % (seed, number), choose.choice(repositories))))
            file = choose.choice(files)
            grants.append((file, self.world.grant(file, f"grant-{seed}-{number}")))
            if choose.random() < 0.4:
                file, grant = grants.pop(choose.randrange(len(grants)))
                self.world.withdraw(file, grant, choose.choice(["withdrawn", "disputed"]))
        return [*repositories, *files]

    def same_as_scan(self, ledger: Ledger, records: list[Record]) -> int:
        """Every field, for every value in use and for some that are not."""
        found = 0
        for field, values in {
            "identity": {subject(item) for item in records},
            "coordinate": {item["payload"]["coordinate"] for item in records},
            "locator.repository_id": {item["payload"]["locator"].get("repository_id", "none") for item in records},
        }.items():
            for value in sorted({*values, "", "absent", "%", "'", "null", "0"}):
                for kind in (GRANT, IDENTITY, OCCURRENCE, "common.note", "absent"):
                    indexed = ledger.find(kind, field, value)
                    self.assertEqual(indexed, scan(ledger, kind, field, value))
                    found += len(indexed)
        return found

    def test_same_records_in_the_same_order(self) -> None:
        for seed in range(3):
            self.assertGreater(self.same_as_scan(self.ledger, self.fill(seed + 1)), 20)

    def test_a_withdrawal_is_found_at_once_and_last(self) -> None:
        file = self.world.source()
        first = self.world.grant(file)
        other = self.world.grant(file, "grant-2")
        self.assertEqual(self.ledger.find(GRANT, "identity", subject(file)), [first, other])
        withdrawn = self.world.withdraw(file, first)
        self.assertEqual(self.ledger.find(GRANT, "identity", subject(file)), [first, other, withdrawn])
        # Fields without an index still work.
        self.assertEqual(self.ledger.find(GRANT, "status", "withdrawn"), [withdrawn])

    def test_a_live_reader_rechecks_grant_history_after_another_connection_writes(self) -> None:
        file = self.world.source()
        identity = subject(file)
        permit = self.world.grant(file)
        reader = Ledger(self.path)
        self.addCleanup(reader.close)
        self.assertEqual(reader.find(GRANT, "identity", identity), [permit])
        withdrawn = self.world.withdraw(file, permit)
        later = self.world.grant(file, "unrelated-history")
        self.assertEqual(reader.find(GRANT, "identity", identity), [permit, withdrawn, later])
        self.assertEqual(reader.find(GRANT, "identity", identity), scan(reader, GRANT, "identity", identity))

    def test_plans(self) -> None:
        self.fill()
        for field, (name, _) in _INDEXED.items():
            new = [row[3] for row in self.ledger.db.execute("EXPLAIN QUERY PLAN " + _EQUAL[field], (GRANT, "x"))]
            self.assertEqual(new, [f"SEARCH records USING INDEX {name} (kind=? AND <expr>=?)"])
            old = [row[3] for row in self.ledger.db.execute("EXPLAIN QUERY PLAN " + OLD_FIND, (GRANT, field, "x"))]
            self.assertEqual(old[1:], ["USE TEMP B-TREE FOR ORDER BY"])
            self.assertIn("(kind=?)", old[0])

    def test_an_older_database(self) -> None:
        records = self.fill()
        drop_indexes(self.ledger)
        rows = self.ledger.db.execute("SELECT * FROM records ORDER BY seq").fetchall()
        self.assertFalse(indexes(self.ledger.db) & self.names)
        for _ in range(2):  # The second time there is nothing left to do.
            again = Ledger(self.path)
            self.addCleanup(again.close)
            self.assertLessEqual(self.names, indexes(again.db))
            self.assertEqual(again.db.execute("SELECT * FROM records ORDER BY seq").fetchall(), rows)
            self.assertGreater(self.same_as_scan(again, records), 20)
        self.assertEqual(again.db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

    def test_a_writer_that_still_runs_the_old_code(self) -> None:
        """It knows nothing of the indexes. SQLite keeps them right all the same."""
        records = self.fill()
        body = self.ledger.db.execute("SELECT body FROM records WHERE kind = ? LIMIT 1", (GRANT,)).fetchone()[0]
        key = json.loads(body)["payload"]["identity"]
        before = len(self.ledger.find(GRANT, "identity", key))
        plain = sqlite3.connect(self.path, isolation_level=None)
        plain.execute("INSERT INTO records (digest, kind, subject, revision, policy_epoch, body)"
                      " VALUES ('d', ?, 's', 1, 0, ?)", (GRANT, body))
        plain.close()
        self.assertEqual(len(self.ledger.find(GRANT, "identity", key)), before + 1)
        self.same_as_scan(self.ledger, records)

    def test_an_index_with_another_meaning_is_replaced(self) -> None:
        records = self.fill()
        drop_indexes(self.ledger)
        for name in self.names:
            self.ledger.db.execute(f"CREATE INDEX {name} ON records(kind) WHERE revision > 1")
        again = Ledger(self.path)
        self.addCleanup(again.close)
        self.assertEqual(again._indexes(self.names), dict(_INDEXED.values()))
        self.same_as_scan(again, records)

    def test_an_interrupted_upgrade_leaves_the_old_state(self) -> None:
        records = self.fill()
        drop_indexes(self.ledger)
        db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(db.close)
        steps = 0

        def stop_in_the_last_index() -> bool:
            nonlocal steps
            steps += db.in_transaction and len(indexes_seen) == 2
            return steps > 3

        indexes_seen: list[str] = []
        db.set_trace_callback(lambda text: indexes_seen.append(text) if text.startswith("CREATE INDEX records_by_") else None)
        db.set_progress_handler(stop_in_the_last_index, 50)
        self.refused("storage_unavailable", Ledger, db)
        self.assertEqual(len(indexes_seen), 2)
        self.assertFalse(db.in_transaction)
        self.assertFalse(indexes(self.ledger.db) & self.names)
        db.set_progress_handler(None, 0)
        self.assertGreater(self.same_as_scan(Ledger(db), records), 20)

    def test_missing_and_odd_identities(self) -> None:
        """Records without the field are in no index. A value of another type never matches text."""
        kinds = {None: "", 7: '"identity":7,', "x": '"identity":"x",', "null": '"identity":null,'}
        for number, text in enumerate(kinds.values()):
            body = ('{"envelope":{},"payload":{%s"n":%d}}' % (text, number)).encode()
            self.ledger.db.execute("INSERT INTO records (digest, kind, subject, revision, policy_epoch, body)"
                                   " VALUES (?, 'odd', ?, 1, 0, ?)", (str(number), str(number), body))
        for value in ("x", "7", "", "null", "None"):
            rows = [self.ledger.db.execute(query, given).fetchall() for query, given in (
                (_EQUAL["identity"], ("odd", value)), (OLD_FIND, ("odd", "identity", value)))]
            self.assertEqual(rows[0], rows[1])
            self.assertEqual(len(rows[0]), value == "x")

    def test_a_rolled_back_append_is_not_found(self) -> None:
        file = self.world.source()
        self.world.grant(file)
        with self.assertRaises(ZeroDivisionError), self.ledger.transaction():
            row = self.ledger.db.execute("SELECT body FROM records WHERE kind = ?", (GRANT,)).fetchone()
            self.ledger.db.execute("INSERT INTO records (digest, kind, subject, revision, policy_epoch, body)"
                                   " VALUES ('d', ?, 's', 1, 0, ?)", (GRANT, row[0]))
            self.assertEqual(len(self.ledger.find(GRANT, "identity", subject(file))), 2)
            raise ZeroDivisionError
        self.assertEqual(len(self.ledger.find(GRANT, "identity", subject(file))), 1)

    def test_several_processes_upgrade_at_once(self) -> None:
        records = self.fill()
        drop_indexes(self.ledger)
        context = multiprocessing.get_context("spawn")
        results = context.Queue()
        workers = [context.Process(target=_open, args=(self.path, results)) for _ in range(4)]
        for worker in workers:
            worker.start()
        for _ in workers:
            self.assertLessEqual(self.names, set(results.get(timeout=60)))
        for worker in workers:
            worker.join()
            self.assertEqual(worker.exitcode, 0)
        self.assertGreater(self.same_as_scan(self.ledger, records), 20)

    def test_a_body_that_is_no_json_is_not_passed_over(self) -> None:
        """The scan failed on it. An index without it could hide a withdrawal, so opening fails."""
        self.fill()
        drop_indexes(self.ledger)
        self.ledger.db.execute("INSERT INTO records (digest, kind, subject, revision, policy_epoch, body)"
                               " VALUES ('d', ?, 's', 1, 0, x'7b')", (GRANT,))
        self.refused("storage_unavailable", Ledger, self.path)
        self.assertFalse(indexes(self.ledger.db) & self.names)

    def test_altered_records_are_still_refused(self) -> None:
        file = self.world.source()
        self.world.grant(file)
        self.ledger.db.execute("DROP TRIGGER records_no_update")
        self.ledger.db.execute(
            "UPDATE records SET body = CAST(replace(CAST(body AS TEXT), ?, ?) AS BLOB) WHERE kind = ?",
            ('"status":"active"', '"status":"disputed"', GRANT),
        )
        self.refused("digest_mismatch", self.ledger.find, GRANT, "identity", subject(file))


if __name__ == "__main__":
    unittest.main()
