"""Envelope, canonical bytes, compatibility and ledger behaviour (#2)."""

import itertools
import json
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fzkml_common import (
    ContractError, Ledger, Reader, canonical, load, loads, payload_digest, reference, seal, verify,
)
from fzkml_common.schema import SCHEMAS, validate
from support import NOW, ContractTest, copy, digest, encode, note, reseal

HERE = Path(__file__).parent


class Canonical(ContractTest):
    def test_known_vector(self) -> None:
        # Frozen by hand. If this changes, every stored digest changes.
        value = {"b": [1, True, None], "a": "\u20ac\n", "\U0001f600": 0, "\ufb33": -1}
        expected = '{"a":"\u20ac\\n","b":[1,true,null],"\U0001f600":0,"\ufb33":-1}'
        self.assertEqual(canonical(value), expected.encode())

    def test_key_order_and_whitespace_do_not_matter(self) -> None:
        record = note()
        shuffled = json.dumps(dict(reversed(record.items())), indent=7).encode()
        self.assertEqual(canonical(load(shuffled)), canonical(record))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_independent_producer_agrees(self) -> None:
        records = [
            loads(path.read_bytes())
            for path in sorted((HERE / "fixtures").glob("*/valid/*.json"))
        ]
        self.assertTrue(records)
        done = subprocess.run(
            ["node", str(HERE / "producers" / "canonical.mjs")],
            input="\n".join(json.dumps(record) for record in records),
            capture_output=True, text=True, check=True,
        )
        ours = [
            f"{item['envelope']['digest']} {item['envelope']['subject']['digest']}"
            for item in records
        ]
        self.assertEqual(done.stdout.split("\n")[:-1], ours)

    def test_limits(self) -> None:
        self.refused("too_deep", loads, b"[" * 33 + b"]" * 33)
        loads(b"[" * 32 + b"1" + b"]" * 32)
        self.refused("too_deep", loads, b"[" * 500_000)
        self.refused("too_large", loads, b" " * ((1 << 20) + 1))
        self.refused("unsupported_number", loads, b"9" * 100_000)
        self.refused("unsupported_number", loads, b"-0")
        self.refused("unsupported_number", canonical, 0.5)
        self.refused("unsupported_type", canonical, {1: 2})

    def test_errors_do_not_echo_content(self) -> None:
        record = copy(note())
        record["envelope"]["purpose"] = "SECRET-MARKER"
        with self.assertRaises(ContractError) as caught:
            verify(reseal(record))
        self.assertNotIn("SECRET-MARKER", str(caught.exception))


class Envelope(ContractTest):
    def test_every_field_is_covered_by_the_digest(self) -> None:
        for field, value in {
            "kind": "common.receipt", "subject": {"id": "x", "digest": digest("0")},
            "revision": 2, "purpose": "training", "actor": {"id": "a:b", "role": "owner"},
            "policy_epoch": 9, "created_at": "2031-01-01T00:00:00Z", "inputs": [],
            "decision": {"outcome": "ALLOW", "reasons": ["x"], "invalidated_by": []},
        }.items():
            record = copy(note(inputs=[
                {"role": "source", "id": "a", "revision": "1", "digest": digest("a")}
            ]))
            record["envelope"][field] = value
            with self.subTest(field), self.assertRaises(ContractError):
                verify(record)

    def test_every_field_is_required(self) -> None:
        for field in note()["envelope"]:
            record = copy(note())
            del record["envelope"][field]
            with self.subTest(field):
                self.refused("schema_violation", verify, record)

    def test_envelope_and_payload_digests_are_domain_separated(self) -> None:
        record = note()
        self.assertNotEqual(payload_digest(record["envelope"]), record["envelope"]["digest"])

    def test_changed_input_changes_the_dependent_record(self) -> None:
        source = note("one")
        changed = note("two")
        verdicts = [
            seal(
                kind="common.note", subject_id="synthetic:verdict", purpose="review",
                payload={"schema_version": "1.0.0", "synthetic": True, "text": "verdict"},
                actor={"id": "test:reviewer", "role": "reviewer"}, policy_epoch=0,
                created_at=NOW, inputs=[reference("evidence", item)], outcome="PASS",
            )["envelope"]["digest"]
            for item in (source, changed)
        ]
        self.assertNotEqual(*verdicts)


class Compatibility(ContractTest):
    """A synthetic 1.1.0 reader and writer, then rollback to the 1.0.0 reader."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name) / "schemas"
        shutil.copytree(SCHEMAS / "common", root / "common")
        text = (root / "common/envelope-1.0.0.json").read_text()
        newer = json.loads(text.replace("1.0.0.json\",\n  \"title", "1.1.0.json\",\n  \"title"))
        newer["properties"]["schema_version"]["const"] = "1.1.0"
        newer["properties"]["trace"] = {"type": "string"}
        (root / "common/envelope-1.1.0.json").write_text(json.dumps(newer))
        self.next = Reader(["1.0.0", "1.1.0"], root)
        record = copy(note())
        record["envelope"].update(schema_version="1.1.0", trace="synthetic")
        self.newer = encode(reseal(record))

    def test_new_reader_reads_both(self) -> None:
        self.next.load(encode(note()))
        self.next.load(self.newer)

    def test_rollback_reads_old_records_and_refuses_new_ones(self) -> None:
        path = Path(self.directory.name) / "ledger.sqlite"
        ledger = Ledger(path, self.next)
        ledger.append(note())
        newer = self.next.load(self.newer)
        newer["envelope"]["subject"]["id"] = "synthetic:note:newer"
        ledger.append(reseal(newer))
        ledger.close()

        rolled_back = Ledger(path)
        self.addCleanup(rolled_back.close)
        self.assertEqual(rolled_back.head("common.note", "synthetic:note:1"), note())
        self.refused("unsupported_version", rolled_back.head, "common.note", "synthetic:note:newer")


class Ledgers(ContractTest):
    def setUp(self) -> None:
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)

    def test_append_is_idempotent(self) -> None:
        self.assertTrue(self.ledger.append(note()))
        self.assertFalse(self.ledger.append(note()))

    def test_revisions_only_move_forward_by_one(self) -> None:
        first = note()
        second = note("two", previous=first)
        self.refused("revision_gap", self.ledger.append, second)
        self.ledger.append(first)
        self.ledger.append(second)
        self.refused("stale_revision", self.ledger.append, note("two, forked", previous=first))
        self.refused("stale_revision", self.ledger.append, note("restarted"))
        self.refused("stale_revision", self.ledger.require_current, first)
        self.ledger.require_current(second)
        other = note("never stored")
        self.refused("broken_lineage", self.ledger.append, note("three", previous=note("2", previous=other)))

    def test_find_and_count(self) -> None:
        for index, text in enumerate(("a", "b", "a")):
            self.ledger.append(note(text, subject_id=f"synthetic:note:{index}"))
        found = self.ledger.find("common.note", "text", "a")
        self.assertEqual(
            [item["envelope"]["subject"]["id"] for item in found],
            ["synthetic:note:0", "synthetic:note:2"],
        )
        self.assertEqual(self.ledger.count("common.note"), 3)
        self.assertEqual(self.ledger.count("common.receipt"), 0)

    def test_policy_epoch(self) -> None:
        first = note()
        self.ledger.append(first)
        self.refused("future_policy_epoch", self.ledger.append, note(subject_id="b", policy_epoch=1))
        self.ledger.advance_epoch("synthetic change")
        self.refused("stale_policy_epoch", self.ledger.require_current, first)
        self.refused("stale_policy_epoch", self.ledger.append, note(subject_id="b"))

    def test_a_record_too_large_to_read_is_never_stored(self) -> None:
        inputs = [
            {"role": "source", "id": f"{index:04}" + "x" * 500, "revision": "x" * 500, "digest": digest("a")}
            for index in range(1000)
        ]
        self.refused("too_large", note, inputs=inputs)

    def test_history_cannot_be_rewritten(self) -> None:
        self.ledger.append(note())
        for statement in (
            "UPDATE records SET revision = 9", "DELETE FROM records", "DELETE FROM epochs",
        ):
            with self.subTest(statement), self.assertRaises(sqlite3.IntegrityError):
                self.ledger.db.execute(statement)

    def test_tampered_storage_is_detected_on_read(self) -> None:
        self.ledger.append(note())
        self.ledger.db.execute("DROP TRIGGER records_no_update")
        self.ledger.db.execute("UPDATE records SET body = CAST(replace(body, 'hello', 'jello') AS BLOB)")
        with self.assertRaises(ContractError):
            self.ledger.head("common.note", "synthetic:note:1")

    def test_failed_transaction_leaves_nothing(self) -> None:
        with self.assertRaises(RuntimeError), self.ledger.transaction():
            self.ledger.append(note())
            raise RuntimeError("interrupted")
        self.assertIsNone(self.ledger.head("common.note", "synthetic:note:1"))

    def test_failed_commit_does_not_leave_the_connection_open(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite"
            ledger, reader = Ledger(path), sqlite3.connect(path, isolation_level=None)
            ledger.db.execute("PRAGMA busy_timeout = 10")
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM records").fetchall()
            self.refused("storage_unavailable", ledger.append, note())
            reader.close()
            self.assertFalse(ledger.db.in_transaction)
            ledger.append(note("later"))
            ledger.close()
            reopened = Ledger(path)
            self.assertEqual(reopened.count("common.note"), 1)
            reopened.close()

    def test_concurrent_writers_cannot_fork_a_subject(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite"
            Ledger(path).close()
            barrier, outcomes = threading.Barrier(8), []

            def write(index: int) -> None:
                ledger = Ledger(path)
                barrier.wait()
                try:
                    ledger.append(note(f"writer {index}"))
                    outcomes.append("stored")
                except ContractError as error:
                    outcomes.append(error.code)
                ledger.close()

            threads = [threading.Thread(target=write, args=(index,)) for index in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sorted(outcomes), ["stale_revision"] * 7 + ["stored"])


class SchemaRules(ContractTest):
    def test_receipt_cannot_claim_acceptance(self) -> None:
        payload = {
            "schema_version": "1.0.0", "source_commit": "0" * 40, "source_tree": "0" * 40,
            "source_clean": True,
            "environment": {"python": "3", "sqlite": "3", "jsonschema": "4", "platform": "linux"},
            "checks": [{
                "command": "true", "expected_exit": 0, "observed_exit": 0, "tests_run": 1,
                "tests_skipped": 0, "output_digest": digest("0"),
            }],
            "not_run": [], "limitations": ["synthetic"], "independent_acceptance": "NOT_OBTAINED",
        }
        validate(payload, "common/receipt-1.0.0.json")
        payload["independent_acceptance"] = "ACCEPTED"
        self.refused("schema_violation", validate, payload, "common/receipt-1.0.0.json")

    def test_a_reused_validator_remembers_nothing(self) -> None:
        good, name = note()["payload"], "common/note-1.0.0.json"
        cases = (
            (None, good), ("unknown_field", {**good, "authorized": True}),
            ("schema_violation", {**good, "text": 1}), ("schema_violation", {}),
        )
        # Every order of two, because a leftover would show in the second.
        for first, second in itertools.product(cases, repeat=2):
            for code, value in (first, second):
                if code:
                    self.refused(code, validate, value, name)
                else:
                    validate(value, name)
        for _ in range(2):
            self.refused("unknown_schema", validate, good, "common/missing-1.0.0.json")

    def test_a_validator_belongs_to_its_own_schemas(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "schemas"
            shutil.copytree(SCHEMAS / "common", root / "common")
            name = "common/note-1.0.0.json"
            schema = json.loads((root / name).read_bytes())
            schema["properties"]["text"] = {"const": "other"}
            (root / name).write_text(json.dumps(schema))
            hello = note()["payload"]
            validate(hello, name)
            self.refused("schema_violation", validate, hello, name, root)
            validate({**hello, "text": "other"}, name, root)
            validate(hello, name)

    def test_threads_can_share_a_validator(self) -> None:
        good, name = note()["payload"], "common/note-1.0.0.json"

        def one(number: int) -> bool:
            try:
                validate(good if number % 2 else {**good, "authorized": True}, name)
            except ContractError as error:
                return number % 2 == 0 and error.code == "unknown_field"
            return number % 2 == 1

        with ThreadPoolExecutor(8) as pool:
            self.assertTrue(all(pool.map(one, range(400))))

    def test_network_is_refused(self) -> None:
        import socket
        with self.assertRaisesRegex(RuntimeError, "network use refused"):
            socket.create_connection(("192.0.2.1", 9), timeout=1)


if __name__ == "__main__":
    unittest.main()
