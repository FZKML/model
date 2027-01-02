"""Acquisition lifecycle, hostile transports, interruption and withdrawal (#10)."""

import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from fzkml_common import ContractError, sha256
from fzkml_common.schema import ROOT, schemas
from intake import Acquisitions, Response
from intake.lifecycle import _BACK, _NEXT, ENDED
from intake_support import CONTENT, FETCHER, ORIGIN, STEPS, IntakeWorld, MockTransport
from source_support import artifact, subject
from support import ContractTest, copy, digest
from trust_support import T0, T1

STATES = (
    "DISCOVERED", "SOURCE_REVIEW", "RIGHTS_REVIEW", "SECURITY_REVIEW", "APPROVED",
    "QUARANTINED", "VERIFIED", "INDEXED", "PUBLISHED",
)
AFTER_PLAN = "2030-01-01T06:00:00Z"


class Intake(ContractTest):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.world = IntakeWorld(self.directory)
        self.addCleanup(lambda: self.world.close())
        self.source, self.id = self.world.start()

    def state(self) -> str:
        return self.world.intake.state(self.id)

    def files(self) -> list[str]:
        return sorted(path.name for path in (self.directory / "bytes").glob("[!.]*"))

    def restart(self) -> list[str]:
        """Drop all memory, reopen from disk and run recovery."""
        serial = self.world.serial
        self.world.close()
        self.world = IntakeWorld(self.directory)
        self.world.serial = max(serial, self.world.serial)  # Otherwise a new order repeats an old one.
        return self.world.intake.recover()


class Lifecycle(Intake):
    def test_full_path_with_a_restart_after_every_checkpoint(self) -> None:
        for name, expected in zip(STEPS, STATES[1:], strict=True):
            self.world.step(name, self.id)
            self.assertEqual(self.restart(), [])
            self.assertEqual(self.state(), expected)
        history = self.world.store.records.history("acquisition.transition", self.id)
        self.assertEqual([item["payload"]["state"] for item in history], list(STATES))
        [decision] = self.world.rights("retrieval")
        with self.world.intake.opened(self.id, "retrieval", decision, T1) as content:
            self.assertEqual(content, CONTENT)

    def test_no_step_can_be_skipped_or_taken_early(self) -> None:
        for position in range(len(STEPS)):
            for later in STEPS[position + 1:]:
                with self.subTest(state=self.state(), step=later):
                    self.refused("invalid_transition", self.world.step, later, self.id)
            self.world.step(STEPS[position], self.id)

    def test_transition_table(self) -> None:
        self.assertEqual([*_NEXT, _NEXT["INDEXED"]], list(STATES))
        self.assertFalse(set(ENDED) & (set(_NEXT) | set(_BACK)))
        declared = schemas()["acquisition/transition-1.0.0.json"]["properties"]["state"]["enum"]
        self.assertEqual(declared, [*STATES, *ENDED])
        text = (ROOT / "src/intake/README.md").read_text()
        self.assertEqual([state for state in declared if f"`{state}`" not in text], [])

    def test_repeating_a_step_changes_nothing(self) -> None:
        world, intake = self.world, self.world.intake
        self.assertEqual(intake.discover(world.plan(self.source), T0), self.id)
        self.assertEqual(intake.submit(self.id, T1), intake.submit(self.id, T1))
        review = world.finding(self.id, "source_review")
        self.assertEqual(
            intake.accept_source(self.id, review, T1), intake.accept_source(self.id, review, T1)
        )
        world.step("rights", self.id)
        world.step("approve", self.id)
        world.step("fetch", self.id)
        transport = MockTransport()
        self.refused("invalid_transition", world.fetch, self.id, transport)
        self.assertEqual(transport.urls, [])
        kept = world.rights("storage")
        self.assertEqual(intake.verify(self.id, kept, T1), intake.verify(self.id, kept, T1))
        self.assertEqual(world.store.records.count("acquisition.transition"), 7)

    def test_time_and_expiry(self) -> None:
        self.world.step("submit", self.id)
        self.refused("not_expired", self.world.intake.expire, self.id, T1)
        review = self.world.finding(self.id, "source_review")
        self.refused("time_went_backwards", self.world.intake.accept_source, self.id, review, T0)
        self.refused("plan_expired", self.world.intake.accept_source, self.id, review, AFTER_PLAN)
        self.world.intake.expire(self.id, AFTER_PLAN)
        self.world.intake.expire(self.id, AFTER_PLAN)
        self.assertEqual(self.state(), "EXPIRED")
        self.refused("invalid_transition", self.world.intake.accept_source, self.id, review, T1)

    def test_plan_limits(self) -> None:
        discover, plan = self.world.intake.discover, self.world.plan
        self.refused("size_exceeded", discover, plan(self.source, max_bytes=10), T0)
        self.refused("artifact_mismatch", discover, plan(self.source, size=5), T0)
        self.refused("artifact_mismatch", discover, plan(self.source, artifact_digest=digest("0")), T0)
        self.refused("destination_not_allowed", discover, plan(self.source, origin="https://evil.invalid/x"), T0)
        self.refused("plan_expired", discover, plan(self.source, max_redirects=1), AFTER_PLAN)
        real = plan(self.source, origin="https://example.com/x", allowed_hosts=["example.com"])
        self.refused("real_acquisition_disabled", discover, real, T0)
        edited = copy(plan(self.source, max_redirects=1))
        edited["payload"]["max_bytes"] = 1 << 30
        self.refused("digest_mismatch", discover, edited, T0)


class Evidence(Intake):
    def test_reviews_must_be_independent_and_exact(self) -> None:
        world = self.world
        world.step("submit", self.id)
        accept = world.intake.accept_source
        self.refused("review_missing", accept, self.id, None, T1)
        own = world.finding(self.id, "source_review", by="same_author")
        self.refused("reviewer_not_independent", accept, self.id, own, T1)
        self.refused("review_mismatch", accept, self.id, world.finding(self.id, "publish"), T1)
        stale = world.finding(self.id, "source_review", resource={"id": self.id, "digest": digest("0")})
        self.refused("review_mismatch", accept, self.id, stale, T1)

    def test_a_reviewer_once_run_by_the_requesters_controller(self) -> None:
        world = self.world
        world.advance(self.id, "verify")
        world.step("index", self.id)
        world.store.remember_controller("reviewer:one", "org-w")
        self.refused("reviewer_not_independent", world.step, "publish", self.id)
        # Every other review of a second acquisition as well.
        self.id = world.intake.discover(world.plan(self.source, "second"), T0)
        world.step("submit", self.id)
        self.refused("reviewer_not_independent", world.step, "source", self.id)

    def test_the_download_review_is_checked_the_same_way(self) -> None:
        self.world.advance(self.id, "approve")
        self.world.store.remember_controller("reviewer:one", "org-w")
        transport = MockTransport()
        self.refused("reviewer_not_independent", self.world.fetch, self.id, transport)
        misshapen = copy(self.world.finding(self.id, "acquire"))
        misshapen["record"]["envelope"]["actor"] = {"id": [1]}
        for broken in ({}, misshapen):
            self.refused("schema_violation", self.world.fetch, self.id, transport, review=broken)
        self.assertEqual((transport.urls, self.state()), ([], "APPROVED"))

    def test_each_operation_needs_its_own_right(self) -> None:
        world = self.world
        world.advance(self.id, "source")
        rights = world.intake.accept_rights
        self.refused("rights_missing", rights, self.id, world.rights("acquisition"), T1)
        self.refused("operation_mismatch", rights, self.id, world.rights("acquisition", "acquisition"), T1)
        self.refused("operation_mismatch", rights, self.id, world.rights("storage", "acquisition"), T1)

    def test_reading_needs_the_right_state_and_operation(self) -> None:
        world = self.world
        world.advance(self.id, "fetch")

        def read(operation: str) -> None:
            with world.intake.opened(self.id, operation, world.rights(operation)[0], T1):
                pass

        self.refused("not_verified", read, "indexing")
        world.step("verify", self.id)
        read("indexing")
        self.refused("not_published", read, "retrieval")
        self.refused("decision_denied", read, "training")

    def test_gate_refusal_stops_before_the_transport(self) -> None:
        self.world.advance(self.id, "approve")
        transport = MockTransport()
        self.refused("review_missing", self.world.fetch, self.id, transport, review=None)
        self.refused("schema_violation", self.world.fetch, self.id, transport, request=None)
        other = self.world.capability(edge="e01", action="acquire", holder=FETCHER)
        self.refused("capability_mismatch", self.world.fetch, self.id, transport, capability=other)
        self.assertEqual(transport.urls, [])
        self.assertEqual(self.state(), "APPROVED")


class Transfer(Intake):
    def setUp(self) -> None:
        super().setUp()
        self.world.advance(self.id, "approve")

    def fails(self, code: str, *responses: Any) -> MockTransport:
        transport = MockTransport(*responses)
        self.refused(code, self.world.fetch, self.id, transport)
        self.assertEqual((self.state(), self.files()), ("APPROVED", []))
        return transport

    def test_truncated_oversized_and_changed_bytes(self) -> None:
        self.fails("size_mismatch", Response(200, [CONTENT[:-1]]))
        self.fails("size_mismatch", Response(200, []))
        self.fails("size_mismatch", Response(200, [CONTENT], declared_length=5))
        self.fails("artifact_mismatch", Response(200, [b"X" + CONTENT[1:]]))
        self.fails("transfer_failed", Response(404, [CONTENT]))
        self.fails("transfer_failed", Response(200, ["text", None]))  # type: ignore[list-item]
        endless = (b"x" * 1000 for _ in iter(int, 1))
        self.fails("size_exceeded", Response(200, endless))
        # Failures leave nothing behind that blocks a clean retry.
        self.world.fetch(self.id)
        self.assertEqual(self.state(), "QUARANTINED")

    def test_redirects(self) -> None:
        good = "https://cdn.invalid/bundle"
        for location in (
            "https://evil.invalid/x", "http://cdn.invalid/x", "https://u@cdn.invalid/x", "/relative",
            "https://cdn.invalid.evil.invalid/x", "https://127.0.0.1/x", "file:///etc/passwd",
        ):
            with self.subTest(location):
                transport = self.fails("destination_not_allowed", Response(302, location=location))
                self.assertEqual(transport.urls, [ORIGIN])
        self.fails("transfer_failed", Response(302))
        self.fails("too_many_redirects", *[Response(302, location=good)] * 3)
        transport = MockTransport(Response(302, location=good), Response(200, [CONTENT]))
        self.world.fetch(self.id, transport)
        self.assertEqual(transport.urls, [ORIGIN, good])

    def during(self, action: Any) -> Response:
        def chunks() -> Any:
            yield CONTENT[:100]
            action()
            yield CONTENT[100:]
        return Response(200, chunks())

    def test_timeout(self) -> None:
        self.fails("transfer_timeout", self.during(lambda: setattr(self.world, "time", 61.0)))

    def test_plan_expiring_during_transfer_leaves_no_file(self) -> None:
        # Seconds before the plan ends, with everything else still valid.
        plan = self.world.plan(self.source, "short", expires_at="2030-01-01T00:01:30Z")
        self.id = self.world.intake.discover(plan, T0)
        self.world.advance(self.id, "approve")
        self.fails("plan_expired", self.during(lambda: setattr(self.world, "time", 45.0)))

    def test_transport_errors_have_stable_codes(self) -> None:
        def broken(error: Exception) -> Any:
            yield CONTENT[:100]
            raise error

        for error, code in (
            (TimeoutError("secret"), "transfer_timeout"), (ConnectionResetError("secret"), "transfer_failed"),
            (RuntimeError("secret"), "transfer_failed"),
        ):
            with self.subTest(type(error).__name__):
                self.fails(code, error)
                self.fails(code, Response(200, broken(error)))
        self.fails("transfer_failed", Response(200, None))  # type: ignore[arg-type]

    def test_changes_during_transfer(self) -> None:
        world = self.world
        grant = world.store.records.head("rights.grant", "rights:grant:bundle")
        assert grant
        self.fails("rights_withdrawn", self.during(lambda: world.withdraw(self.source, grant)))

    def test_withdrawal_stops_consuming_transfer(self) -> None:
        grant = self.world.store.records.head("rights.grant", "rights:grant:bundle")
        assert grant

        def chunks() -> Any:
            yield CONTENT[:100]
            self.world.withdraw(self.source, grant)
            yield CONTENT[100:200]
            self.fail("consumed another chunk after rights withdrawal")

        self.fails("rights_withdrawn", Response(200, chunks()))

    def test_withdrawal_prevents_opening_redirect(self) -> None:
        grant = self.world.store.records.head("rights.grant", "rights:grant:bundle")
        assert grant
        transport = MockTransport(Response(302, location="https://cdn.invalid/bundle"))
        open_response = transport.open

        def withdraw_on_response(url: str, timeout_seconds: float) -> Response:
            response = open_response(url, timeout_seconds)
            self.world.withdraw(self.source, grant)
            return response

        with mock.patch.object(transport, "open", side_effect=withdraw_on_response):
            self.refused("rights_withdrawn", self.world.fetch, self.id, transport)
        self.assertEqual(transport.urls, [ORIGIN])
        self.assertEqual((self.state(), self.files()), ("APPROVED", []))

    def test_conflict_reported_during_transfer(self) -> None:
        swapped = artifact(b"replacement")
        self.fails("rights_conflicting", self.during(lambda: self.world.add(swapped)))

    def test_stop_during_transfer(self) -> None:
        self.fails("stopped", self.during(lambda: self.world.store.stop("synthetic:incident")))

    def test_revocation_during_transfer(self) -> None:
        order = self.world.order(self.id, "revoke")
        transport = MockTransport(self.during(lambda: self.world.intake.order(order, T1)))
        self.refused("invalid_transition", self.world.fetch, self.id, transport)
        self.assertEqual((self.state(), self.files()), ("REVOKED", []))

    def test_rights_expiring_during_transfer(self) -> None:
        self.world.time = 0.0
        late = "2030-01-01T00:15:30Z"
        decisions = self.world.rights("acquisition", "storage")
        with mock.patch.object(self.world.gate, "check") as check:
            check.return_value.allowed = True
            self.refused(
                "decision_expired", self.world.fetch, self.id,
                MockTransport(self.during(lambda: setattr(self.world, "time", 50.0))),
                now=late, decisions=decisions,
            )
        self.assertEqual((self.state(), self.files()), ("APPROVED", []))


class Interruption(Intake):
    def test_crash_between_the_file_and_the_record(self) -> None:
        self.world.advance(self.id, "approve")
        with mock.patch.object(self.world.intake, "_write", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.world.fetch(self.id)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.state(), "APPROVED")
        self.assertEqual(len(self.restart()), 1)
        self.assertEqual(self.files(), [])
        self.world.fetch(self.id)
        self.assertEqual(self.state(), "QUARANTINED")

    def test_crash_during_download_leaves_only_a_partial_file(self) -> None:
        self.world.advance(self.id, "approve")
        partial = self.directory / "bytes" / "partial-synthetic"
        partial.mkdir()
        (partial / "bytes").write_bytes(CONTENT[:10])
        self.assertEqual(self.restart(), ["partial-synthetic"])
        self.assertEqual(self.files(), [])

    def test_crash_between_revocation_and_deletion(self) -> None:
        self.world.advance(self.id, "verify")
        order = self.world.order(self.id, "revoke")
        with mock.patch.object(self.world.intake, "_discard", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.world.intake.order(order, T1)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.state(), "REVOKED")
        self.assertEqual(len(self.restart()), 1)
        self.assertEqual(self.files(), [])

    def test_recovery_never_adopts_a_foreign_directory(self) -> None:
        precious = self.directory / "precious"
        precious.mkdir()
        (precious / "thesis.txt").write_text("synthetic")
        world = self.world
        self.refused("directory_not_empty", Acquisitions, world.engine, world.gate, precious)
        self.assertTrue((precious / "thesis.txt").exists())

    def test_recovery_never_works_in_another_stores_directory(self) -> None:
        self.world.advance(self.id, "fetch")
        elsewhere = self.directory / "elsewhere"
        elsewhere.mkdir()
        other = IntakeWorld(elsewhere)
        self.addCleanup(other.close)
        self.refused(
            "directory_not_ours", Acquisitions, other.engine, other.gate, self.directory / "bytes"
        )
        self.assertEqual(len(self.files()), 1)

    def test_restoring_an_old_ledger_does_not_undo_a_revocation(self) -> None:
        self.world.advance(self.id, "publish")
        self.world.close()
        old = (self.directory / "ledger.sqlite").read_bytes()
        self.world = IntakeWorld(self.directory)
        self.world.intake.order(self.world.order(self.id, "revoke"), T1)
        self.world.close()
        (self.directory / "ledger.sqlite").write_bytes(old)
        self.assertEqual(self.restart(), [])
        self.assertEqual((self.state(), self.files()), ("REVOKED", []))

    def test_two_workers_cannot_both_quarantine(self) -> None:
        self.world.advance(self.id, "approve")
        rival = IntakeWorld(self.directory)
        rival.serial += 500
        self.addCleanup(rival.close)

        def chunks() -> Any:
            yield CONTENT[:10]
            rival.fetch(self.id)
            yield CONTENT[10:]

        self.refused("invalid_transition", self.world.fetch, self.id, MockTransport(Response(200, chunks())))
        self.assertEqual((self.state(), len(self.files())), ("QUARANTINED", 1))
        self.world.step("verify", self.id)

    def test_changed_or_missing_quarantine_file(self) -> None:
        self.world.advance(self.id, "fetch")
        path = self.directory / "bytes" / self.files()[0]
        path.unlink()
        self.refused("bytes_missing", self.world.step, "verify", self.id)
        self.assertEqual(self.state(), "APPROVED")
        for damaged in (CONTENT + b"!", CONTENT[:-1], b"", CONTENT[:-1] + b"!"):
            self.world.fetch(self.id)
            path.chmod(0o600)
            path.write_bytes(damaged)
            self.refused("artifact_mismatch", self.world.step, "verify", self.id)
            self.assertEqual((self.state(), self.files()), ("APPROVED", []))
        self.world.fetch(self.id)
        self.world.step("verify", self.id)
        self.assertEqual(self.state(), "VERIFIED")

    def test_missing_bytes_cannot_be_published(self) -> None:
        self.world.advance(self.id, "index")
        path = self.directory / "bytes" / self.files()[0]
        path.unlink()
        self.refused("bytes_missing", self.world.step, "publish", self.id)
        self.assertEqual(self.state(), "INDEXED")


class Damage(Intake):
    """Bytes that went bad after they were accepted, and rights that did."""

    def spoil(self, content: bytes | None = None) -> None:
        path = self.directory / "bytes" / self.files()[0]
        path.unlink()
        if content is not None:
            path.write_bytes(content)

    def test_reconcile_sends_damaged_bytes_back_from_every_state(self) -> None:
        for until in ("fetch", "verify", "index", "publish"):
            for content, reason in ((None, "bytes_missing"), (CONTENT[:7], "artifact_mismatch")):
                with self.subTest(until=until, reason=reason):
                    self.setUp()
                    self.world.advance(self.id, until)
                    self.assertEqual(self.world.intake.reconcile(T1), {})
                    self.spoil(content)
                    self.assertEqual(self.restart(), [])
                    self.assertEqual(self.world.intake.reconcile(T1), {self.id: reason})
                    self.assertEqual((self.state(), self.files()), ("APPROVED", []))
                    self.assertIsNone(self.world.intake.head(self.id)["payload"]["index_digest"])
                    self.assertEqual(self.world.intake.reconcile(T1), {})

    def test_used_evidence_does_not_bring_damaged_bytes_back(self) -> None:
        self.world.advance(self.id, "approve")
        review = self.world.finding(self.id, "acquire")
        self.world.fetch(self.id, review=review)
        self.spoil()
        self.world.intake.reconcile(T1)
        transport = MockTransport()
        self.refused("evidence_already_used", self.world.fetch, self.id, transport, review=review)
        self.assertEqual(transport.urls, [])

    def test_a_directory_or_link_in_place_of_the_bytes(self) -> None:
        def folder(path: Path) -> None:
            (path / "deep").mkdir(parents=True)
            (path / "deep" / "file").write_bytes(CONTENT)

        def link(path: Path) -> None:
            elsewhere = Path(self.enterContext(tempfile.TemporaryDirectory())) / "same"
            elsewhere.write_bytes(CONTENT)
            path.symlink_to(elsewhere)

        for put, recovers in ((folder, True), (folder, False), (link, True)):
            with self.subTest(put.__name__, recovers=recovers):
                self.setUp()
                self.world.advance(self.id, "verify")
                self.spoil()
                put(self.world.intake._path(self.id))
                if recovers:
                    self.assertEqual(len(self.restart()), 1)
                self.assertEqual(self.world.intake.reconcile(T1), {self.id: "bytes_missing"})
                self.assertEqual((self.state(), self.files()), ("APPROVED", []))

    def test_reconcile_works_while_stopped_and_is_never_undone(self) -> None:
        self.world.advance(self.id, "publish")
        self.spoil()
        self.world.store.stop("synthetic:incident")
        with self.world.store.transaction():
            self.refused("inside_transaction", self.world.intake.reconcile, T1)
        self.assertEqual(self.world.intake.reconcile(T1), {self.id: "bytes_missing"})

    def test_damage_is_not_a_way_past_an_ended_acquisition(self) -> None:
        self.world.advance(self.id, "verify")
        self.world.intake.order(self.world.order(self.id, "revoke"), T1)
        self.assertEqual(self.world.intake.reconcile(T1), {})
        self.assertEqual(self.state(), "REVOKED")

    def test_quarantine_is_not_released_without_a_live_storage_right(self) -> None:
        world, intake = self.world, self.world.intake
        world.advance(self.id, "fetch")
        early = world.rights("storage")
        self.refused("rights_missing", intake.verify, self.id, [], T1)
        self.refused("operation_mismatch", intake.verify, self.id, world.rights("indexing"), T1)
        self.refused("decision_expired", intake.verify, self.id, early, "2030-01-01T00:16:00Z")
        grant = world.store.records.head("rights.grant", "rights:grant:bundle")
        assert grant is not None
        ended = world.withdraw(self.source, grant)
        self.refused("rights_withdrawn", intake.verify, self.id, early, T1)
        # The same right given again does not revive a decision that relied on the old one.
        world.withdraw(self.source, ended, status="active")
        self.refused("stale_authorization", intake.verify, self.id, early, T1)
        self.assertEqual((self.state(), len(self.files())), ("QUARANTINED", 1))
        world.step("verify", self.id)
        self.assertEqual(self.state(), "VERIFIED")

    def test_invalid_digests_are_refused(self) -> None:
        self.world.advance(self.id, "verify")
        for bad in ("", "0" * 64, "sha256:" + "0" * 63, "sha256:" + "A" * 64, "md5:" + "0" * 32):
            with self.subTest(bad):
                self.refused(
                    "schema_violation", self.world.intake.index, self.id, bad, self.world.rights("indexing"), T1
                )
                self.refused("schema_violation", self.world.plan, self.source, artifact_digest=bad)
        self.assertEqual(self.state(), "VERIFIED")


# Runs in a process of its own, which kills itself at the chosen moment.
_VICTIM = """
import os, signal, sys
from pathlib import Path
from unittest import mock
import offline
offline.install()
from intake import Response, lifecycle
from intake_support import CONTENT, IntakeWorld, MockTransport
from trust_support import T1

def die(*_, **__):
    os.kill(os.getpid(), signal.SIGKILL)

def chunks():
    yield CONTENT[:100]
    die()

where, directory, acquisition = sys.argv[1:]
world = IntakeWorld(Path(directory))
if where == "download":
    world.fetch(acquisition, MockTransport(Response(200, chunks())))
elif where == "moved":
    with mock.patch.object(lifecycle.Acquisitions, "_advance", die):
        world.fetch(acquisition)
elif where == "commit":
    # Written, but the transaction has not ended.
    write = lifecycle.Acquisitions._write
    with mock.patch.object(lifecycle.Acquisitions, "_write", lambda *a, **k: (write(*a, **k), die())):
        world.fetch(acquisition)
else:
    with mock.patch.object(lifecycle.Acquisitions, "_discard", die):
        world.intake.order(world.order(acquisition, "revoke"), T1)
"""


class Killed(Intake):
    def kill(self, where: str) -> None:
        self.world.close()
        paths = os.pathsep.join(str(ROOT / name) for name in ("src", "tests", "tools"))
        done = subprocess.run(
            [sys.executable, "-c", _VICTIM, where, str(self.directory), self.id],
            env={**os.environ, "PYTHONPATH": paths}, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)

    def test_killed_while_fetching(self) -> None:
        self.world.advance(self.id, "approve")
        # Once the file has moved, its empty working directory is left over as well.
        for where, left_over in (("download", 1), ("moved", 2), ("commit", 2)):
            with self.subTest(where):
                self.kill(where)
                self.assertEqual(len(self.restart()), left_over)
                self.assertEqual((self.state(), self.files()), ("APPROVED", []))
                self.assertEqual(self.world.intake.reconcile(T1), {})
        self.world.fetch(self.id)
        self.world.step("verify", self.id)
        self.assertEqual(self.state(), "VERIFIED")

    def test_killed_between_revocation_and_deletion(self) -> None:
        self.world.advance(self.id, "publish")
        self.kill("revoke")
        self.assertEqual(len(self.restart()), 1)
        self.assertEqual((self.state(), self.files()), ("REVOKED", []))


class Backwards(Intake):
    def test_rollback_needs_fresh_evidence_to_undo(self) -> None:
        world, intake = self.world, self.world.intake
        world.advance(self.id, "index")
        review = world.finding(self.id, "publish")
        intake.publish(self.id, review, world.rights("retrieval"), T1)
        rollback = world.order(self.id, "rollback")
        intake.order(rollback, T1)
        intake.order(rollback, T1)
        self.assertEqual(self.state(), "INDEXED")
        self.refused("evidence_already_used", intake.publish, self.id, review, world.rights("retrieval"), T1)
        world.step("publish", self.id)
        self.refused("evidence_already_used", intake.order, rollback, T1)
        self.assertEqual(self.state(), "PUBLISHED")

    def test_rehearse_rollback_from_every_state_with_a_restart(self) -> None:
        """Forward to each state, back to the start one step at a time, and forward again."""
        for last in STEPS[STEPS.index("fetch"):]:
            with self.subTest(last):
                self.setUp()
                self.world.advance(self.id, last)
                reached = self.state()
                for _ in range(STEPS.index(last) - STEPS.index("approve")):
                    self.world.intake.order(self.world.order(self.id, "rollback"), T1)
                    self.assertEqual(self.restart(), [])
                    self.assertEqual(len(self.files()), int(self.state() != "APPROVED"))
                self.assertEqual(self.state(), "APPROVED")
                for name in STEPS[STEPS.index("fetch"):STEPS.index(last) + 1]:
                    self.world.step(name, self.id)
                    self.assertEqual(self.restart(), [])
                self.assertEqual((self.state(), len(self.files())), (reached, 1))

    def test_rolling_one_back_leaves_the_others(self) -> None:
        self.world.advance(self.id, "publish")
        first = self.id
        self.id = self.world.intake.discover(self.world.plan(self.source, "second"), T0)
        self.world.advance(self.id, "publish")
        self.world.intake.order(self.world.order(self.id, "revoke"), T1)
        self.assertEqual((self.state(), self.files()), ("REVOKED", [first.split(":")[1]]))
        with self.world.intake.opened(first, "retrieval", self.world.rights("retrieval")[0], T1) as content:
            self.assertEqual(content, CONTENT)

    def test_refusals_and_receipts_quote_nothing_from_the_transport(self) -> None:
        canary = "zebrafinch-canary-7731"
        self.world.advance(self.id, "approve")
        for response in (
            RuntimeError(canary), Response(200, [canary.encode()]), Response(302, location=f"https://{canary}.invalid/"),
            Response(302, location=canary),
        ):
            with self.assertRaises(ContractError) as caught:
                self.world.fetch(self.id, MockTransport(response))
            error = caught.exception
            self.assertNotIn(canary, f"{error!r} {error} {error.__dict__} {error.__cause__}")
        for name in ("store.sqlite", "ledger.sqlite"):
            self.assertNotIn(canary.encode(), (self.directory / name).read_bytes())
        self.assertEqual(self.files(), [])

    def test_rollback_to_the_start_deletes_the_bytes(self) -> None:
        self.world.advance(self.id, "publish")
        for expected in ("INDEXED", "VERIFIED", "QUARANTINED", "APPROVED"):
            self.assertEqual(len(self.files()), 1)
            self.world.intake.order(self.world.order(self.id, "rollback"), T1)
            self.assertEqual(self.state(), expected)
        self.assertEqual(self.files(), [])
        self.refused("invalid_transition", self.world.intake.order, self.world.order(self.id, "rollback"), T1)

    def test_a_rolled_back_download_needs_a_new_review(self) -> None:
        self.world.advance(self.id, "approve")
        review = self.world.finding(self.id, "acquire")
        self.world.fetch(self.id, review=review)
        self.world.intake.order(self.world.order(self.id, "rollback"), T1)
        transport = MockTransport()
        self.refused("evidence_already_used", self.world.fetch, self.id, transport, review=review)
        self.assertEqual(transport.urls, [])
        self.world.fetch(self.id)

    def test_an_outer_transaction_cannot_undo_an_order(self) -> None:
        self.world.advance(self.id, "fetch")
        order = self.world.order(self.id, "revoke")
        with self.world.store.transaction():
            self.refused("inside_transaction", self.world.intake.order, order, T1)
            self.refused("inside_transaction", self.world.intake.expire, self.id, AFTER_PLAN)
        self.assertEqual(len(self.files()), 1)

    def test_revoke_works_from_every_state_even_while_stopped(self) -> None:
        for last in (None, *STEPS):
            with self.subTest(last):
                self.setUp()
                if last:
                    self.world.advance(self.id, last)
                self.world.store.stop("synthetic:incident")
                self.refused("stopped", self.world.step, "submit", self.id)
                self.world.intake.order(self.world.order(self.id, "revoke"), T1)
                self.assertEqual((self.state(), self.files()), ("REVOKED", []))
                self.refused(
                    "invalid_transition", self.world.intake.order, self.world.order(self.id, "revoke"), T1
                )

    def test_reject_only_before_fetching(self) -> None:
        self.world.advance(self.id, "fetch")
        self.refused("invalid_transition", self.world.intake.order, self.world.order(self.id, "reject"), T1)
        self.setUp()
        self.world.intake.order(self.world.order(self.id, "reject"), T1)
        self.assertEqual(self.state(), "REJECTED")

    def test_orders_are_authenticated(self) -> None:
        order = self.world.order(self.id, "revoke")
        order["auth"]["mac"] = "0" * 64
        self.refused("unauthenticated", self.world.intake.order, order, T1)
        worker = self.world.order(self.id, "revoke", by="agent", role="capability_holder")
        self.refused("role_not_held", self.world.intake.order, worker, T1)
        self.refused("schema_violation", self.world.intake.order, {"order": "revoke"}, T1)

    def test_withdrawn_rights_stop_reading_published_bytes(self) -> None:
        self.world.advance(self.id, "publish")
        [decision] = self.world.rights("retrieval")
        grant = self.world.store.records.head("rights.grant", "rights:grant:bundle")
        assert grant
        self.world.withdraw(self.source, grant)
        with self.assertRaises(ValueError), self.world.intake.opened(self.id, "retrieval", decision, T1):
            self.fail("bytes were handed out")

    def test_identity_names_what_was_stored(self) -> None:
        self.world.advance(self.id, "verify")
        self.world.engine.registry.require(subject(self.source), CONTENT)
        self.assertEqual(self.files(), [self.id.split(":")[1]])
        self.assertEqual(sha256(CONTENT), self.source["payload"]["artifact"]["digest"])
