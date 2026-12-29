"""Parsing through the worker lifecycle, with a mock worker and synthetic sources (#12)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import parsing.service
import parsing_support
from fzkml_common import canonical, load
from parsing import CEILINGS, Placement
from parsing_support import JSON, MARKDOWN, TEXT, ParsingWorld, stored, tarred, zipped
from support import ContractTest, digest, note, reseal
from trust_support import T1


class ThroughWorker(ContractTest):
    def setUp(self) -> None:
        self.world = ParsingWorld()
        self.addCleanup(self.world.close)

    def parse(self, data: bytes = TEXT, format: str = "text", act: Any = None, source: Any = None, serial: int = 0,
              place: Any = None, **limits: int) -> Any:
        world = self.world
        source = source or world.document(data)
        request = world.request(source, format, **limits)
        place = (place or world.place)(request, act)
        return world.parsing.parse(
            request, data, crossing=world.permit(request, serial), rights=world.rights(source), now=T1, worker=place)

    def ends(self, reason: str, act: Callable[[Path, Any], object], *, again: bool, **options: Any) -> Any:
        """No document leaves, and the same bytes may or may not be tried again."""
        world = self.world
        world.time = T1
        source = world.document(TEXT + str(world.documents).encode())
        data = TEXT + str(world.documents - 1).encode()
        outcome = self.parse(data, act=act, source=source, **options)
        run = outcome.run["payload"]
        self.assertEqual((run["status"], run["reason"], outcome.document, run["output"]), ("QUARANTINED", reason, None, None))
        self.assertEqual(world.runner.workspaces.leftovers(), [])
        world.time = T1
        world.backend.clean = True
        if again:
            self.assertIsNotNone(self.parse(data, source=source, serial=1).document)
        else:
            self.refused("quarantined", self.parse, data, source=source, serial=1)
        return outcome.run


class Accepted(ThroughWorker):
    def test_same_document_as_in_process(self) -> None:
        for data, format in (
            (TEXT, "text"), (MARKDOWN, "markdown"), (JSON, "json"), (stored(), "zip"), (tarred(), "tar"),
        ):
            with self.subTest(format):
                world = self.world
                source = world.document(data)
                request = world.request(source, format)
                rights = world.rights(source)
                here = world.parsing.parse(request, data, crossing=world.permit(request), rights=rights, now=T1)
                there = world.parsing.parse(
                    request, data, crossing=world.permit(request, 1), rights=rights, now=T1, worker=world.place(request))
                self.assertEqual(here.document["payload"], there.document["payload"])
                self.assertEqual(there.run["payload"]["attempt"], 2)

    def test_receipt_names_the_worker_run_and_that_it_was_a_mock(self) -> None:
        run = self.parse().run["payload"]
        worker = self.world.store.records.history("worker.run")[-1]
        self.assertEqual(run["isolation"], "worker")
        self.assertEqual(run["worker"], {"run": worker["envelope"]["digest"], "state": "SUCCEEDED", "boundary": "mock"})

    def test_worker_does_not_dispatch_the_registered_parser_in_the_caller(self) -> None:
        """Only the worker produces output. The caller still verifies it against the input."""
        for data, format in ((TEXT, "text"), (JSON, "json"), (stored(), "zip"), (tarred(), "tar")):
            source = self.world.document(data)
            request = self.world.request(source, format)
            place = self.world.place(request)
            broken = {key: (formats, mock.Mock(side_effect=AssertionError)) for key, (formats, _) in parsing.PARSERS.items()}
            with mock.patch.object(self.world.parsing, "_execute", side_effect=AssertionError), \
                    mock.patch.object(parsing.service, "PARSERS", broken):
                outcome = self.world.parsing.parse(
                    request, data, crossing=self.world.permit(request), rights=self.world.rights(source), now=T1, worker=place)
            self.assertIsNotNone(outcome.document)


class Quarantined(ThroughWorker):
    def test_worker_cannot_turn_unambiguous_json_validation_into_a_text_echo(self) -> None:
        def copy_source(data, limits, meter):
            return {"segments": [{"kind": "data", "start_line": 1, "end_line": 1, "text": data.decode()}], "members": []}

        registry = {**parsing_support.PARSERS, ("json", "1.0.0"): (("json",), copy_source)}
        for data, reason in (
            (b'{"a": 1, "\\u0061": 2}', "malformed_document"),
            (b'{"key":}', "malformed_document"),
            (b"[" * 129 + b"0" + b"]" * 129, "too_deep"),
        ):
            with self.subTest(reason=reason), mock.patch.object(parsing_support, "PARSERS", registry):
                result = self.parse(data, "json")
                self.assertEqual(result.run["payload"]["worker"]["state"], "SUCCEEDED")
                self.assertEqual((result.run["payload"]["reason"], result.document), (reason, None))

    def test_output_that_does_not_match_the_source(self) -> None:
        def change(**changes: Any) -> Callable[[Path, Any], object]:
            def act(path: Path, step: Any) -> None:
                record = load(path.read_bytes())
                record["payload"].update(changes)
                path.write_bytes(canonical(reseal(record)))
            return act

        self.ends("output_incomplete", change(segments=[]), again=False)
        self.ends("unexpected_output", change(hidden_characters=3), again=False)
        self.ends("unexpected_output", change(format="markdown"), again=False)
        self.ends("schema_violation", change(trusted=True), again=False)

    def test_files_that_are_not_the_document(self) -> None:
        for reason, act in (
            ("unexpected_output", lambda path, _: path.write_bytes(canonical(note()))),
            ("malformed_json", lambda path, _: path.write_bytes(b"{")),
            ("missing_output", lambda path, _: path.unlink()),
            ("unexpected_output", lambda path, _: (path.parent / "more").touch()),
            ("output_too_large", lambda path, _: path.write_bytes(b" " * ((1 << 20) + 1))),
        ):
            with self.subTest(reason):
                self.ends(reason, act, again=False)

    def test_a_document_that_makes_the_worker_break(self) -> None:
        self.world.backend.code = 1
        source = self.world.document(TEXT)
        self.assertEqual(self.parse(source=source).run["payload"]["reason"], "nonzero_exit")
        self.world.backend.code = 0
        self.refused("quarantined", self.parse, source=source, serial=1)
        usage = dict(self.world.backend.usage)
        self.world.backend.usage["memory_bytes"] = 513 << 20
        other = self.world.document(MARKDOWN)
        self.assertEqual(self.parse(MARKDOWN, source=other).run["payload"]["reason"], "limit_exceeded")
        self.world.backend.usage = usage
        self.refused("quarantined", self.parse, MARKDOWN, source=other, serial=1)


class NotTheDocumentsFault(ThroughWorker):
    def test_time_and_cancellation(self) -> None:
        def slow(path: Path, step: Any) -> None:
            self.world.pass_time(41)
            step()

        run = self.ends("time_exceeded", slow, again=True)
        self.assertEqual(run["payload"]["worker"]["state"], "TIMED_OUT")

        def cancel(path: Path, step: Any) -> None:
            lease = self.world.store.records.history("worker.run")[-1]["payload"]["lease"]
            self.world.end(lease)
            step()

        self.assertEqual(self.ends("lease_ended", cancel, again=True)["payload"]["worker"]["state"], "CANCELLED")

    def test_a_broken_backend(self) -> None:
        def fail(path: Path, step: Any) -> None:
            raise OSError

        self.ends("backend_failed", fail, again=True)

    def test_failed_teardown_returns_nothing(self) -> None:
        self.world.backend.clean = False
        source = self.world.document(TEXT)
        outcome = self.parse(source=source)
        self.assertEqual((outcome.run["payload"]["reason"], outcome.document), ("teardown_failed", None))
        self.refused("slot_unclean", self.parse, source=source, serial=1)
        self.world.backend.clean = True
        self.world.runner.recover()
        self.assertIsNotNone(self.parse(source=source, serial=2).document)

    def test_refused_before_the_run_leaves_no_trace(self) -> None:
        source = self.world.document(TEXT)

        def other_decision(request: Any, act: Any) -> Placement:
            place = self.world.place(request, act)
            return Placement(place.runner, place.image, self.world.decide(self.world.job()))

        self.refused("resource_mismatch", self.parse, source=source, place=other_decision)
        self.assertEqual(self.world.store.records.history("parser.run"), [])
        self.assertIsNotNone(self.parse(source=source, serial=1).document)

    def test_an_interrupted_process_leaves_no_document(self) -> None:
        def interrupt(path: Path, step: Any) -> None:
            raise KeyboardInterrupt

        source = self.world.document(TEXT)
        with self.assertRaises(KeyboardInterrupt):
            self.parse(source=source, act=interrupt)
        self.assertEqual(self.world.store.records.history("parser.run"), [])
        self.assertIsNotNone(self.parse(source=source, serial=1).document)


class StillClosed(ThroughWorker):
    def test_real_sources_never_reach_the_worker(self) -> None:
        from source_support import identity
        real = self.world.add(identity(
            "acquired_artifact", {"name": "real", "artifact_class": "other"}, "r1", TEXT, ecosystem="web"))
        self.refused("isolation_required", self.parse, source=real)
        self.assertEqual(self.world.backend.calls, [])

    def test_an_archive_that_cannot_be_checked(self) -> None:
        """The worker may well be right about a compressed archive. Nobody outside could tell."""
        data = zipped()
        source = self.world.document(data)
        run = self.parse(data, "zip", source=source).run["payload"]
        self.assertEqual((run["status"], run["reason"], run["output"]), ("QUARANTINED", "listing_not_verifiable", None))
        self.assertEqual(run["worker"]["state"], "SUCCEEDED")
        self.refused("quarantined", self.parse, data, "zip", source=source, serial=1)

    def test_a_statement_that_is_no_image(self) -> None:
        self.refused("schema_violation", self.parse, place=lambda request, act: Placement(self.world.runner, {}, note()))

    def test_rights_withdrawn_while_the_worker_ran(self) -> None:
        source = self.world.document(TEXT)

        def withdraw(path: Path, step: Any) -> None:
            self.world.withdraw(source, self.world.store.records.history("rights.grant")[-1])

        self.refused("rights_withdrawn", self.parse, source=source, act=withdraw)
        self.assertEqual(self.world.store.records.history("parser.run"), [])

    def test_rights_that_expire_while_the_worker_ran(self) -> None:
        world = self.world
        source = world.document(TEXT)
        request = world.request(source)

        def wait(path: Path, step: Any) -> None:
            world.pass_time(20)
            step()

        place = world.place(request, wait)
        rights = world.rights(source, expires_at="2030-01-01T00:01:10Z")
        world.time = "2030-01-01T00:01:00Z"
        self.refused("decision_expired", world.parsing.parse, request, TEXT, crossing=world.permit(request), rights=rights,
                     now=world.time, worker=place)
        self.assertEqual(world.store.records.history("parser.run"), [])

    def test_the_job_fits_its_profile_at_every_limit(self) -> None:
        self.assertIsNotNone(self.parse(seconds=CEILINGS["seconds"]).document)
        self.assertIsNotNone(self.parse(MARKDOWN, "markdown", seconds=1).document)

    def test_receipts_hold_no_content(self) -> None:
        run = self.parse().run
        self.assertNotIn("paragraph", json.dumps(run))
        self.assertNotIn(digest("9"), json.dumps(run["payload"]["worker"]))
