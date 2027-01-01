"""What product CI files say, and what they leave out (#25)."""


import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from gen.ci_output import DIAGNOSTICS, EVIDENCE, GATES, JOURNAL, MATRIX, ONE, OUTCOME, RUN, SAMPLES, core_outputs, read
from support import ContractTest

PULL = {**RUN, "event": "pull_request", "head_sha": "c" * 40}
EV = "fzkml-os/evidence-1"


def outcomes(record: Any) -> dict[str, str]:
    return {item["id"]: item["outcome"] for item in record["payload"]["assertions"]}


class Every(ContractTest):
    def test_what_each_format_leaves_out(self) -> None:
        # The table in adapters/core/SIGNALS.md. A product change that closes a gap shows up here.
        always = {"head_commit", "toolchain", "workflow_blob"}
        expected = {
            "fzkml/ci-run-1.0.0": {"repository", "job", "clean_tree", "runner_image", "reproduction", "files"},
            "fzkml/research-outcome-1": {"repository", "job", "clean_tree", "runner_image", "reproduction", "files", "assertions"},
            "fzkml/evidence-gates-1.0.0": {"repository", "job", "runner_image", "reproduction"},
            EV: {"repository", "job", "run_id", "attempt", "runner_image"},
            "fzkml-os/ci-diagnostics": {"clean_tree", "reproduction", "files", "assertions"},
            "fzkml-os/test-matrix-result": {"repository", "job", "run_id", "attempt", "tested_commit", "clean_tree",
                                            "runner_image", "reproduction", "files"},
        }
        found = {name: set(read(name)["payload"]["missing"]) for name in SAMPLES}
        self.assertEqual(found, {name: always | rest for name, rest in expected.items()})

    def test_never_a_decision(self) -> None:
        for name in SAMPLES:
            decision = read(name)["envelope"]["decision"]
            self.assertEqual((decision["outcome"], decision["reasons"]), ("NO_DECISION", ["producer_output_only"]))

    def test_binding_to_a_run(self) -> None:
        binding = {name: read(name)["payload"]["binding"] for name in SAMPLES}
        self.assertEqual({name for name, value in binding.items() if value == "EXACT"},
                         {"fzkml/ci-run-1.0.0", "fzkml/research-outcome-1", "fzkml/evidence-gates-1.0.0", "fzkml-os/ci-diagnostics"})
        self.assertEqual(read(EV, run=None)["payload"]["binding"], "UNCHECKED")
        for name in SAMPLES:  # The tested commit of a pull request is a merge. No file names the head.
            self.assertEqual(read(name, run=PULL)["payload"]["binding"], "PARTIAL")

    def test_another_run_attempt_or_commit(self) -> None:
        for name in set(SAMPLES) - {EV, "fzkml-os/test-matrix-result"}:
            for change in ({"id": 102}, {"run_attempt": 2}, {"head_sha": "c" * 40}):
                self.refused("wrong_run", read, name, run={**RUN, **change})
        self.refused("wrong_run", read, EV, run={**RUN, "head_sha": "c" * 40})

    def test_repository_and_job_use_trusted_context_when_present(self) -> None:
        name = "fzkml-os/ci-diagnostics"
        run = {**RUN, "repository": {"full_name": "fzkml/FZKML-OS"}}
        self.assertEqual(read(name, run=run, job="os-kernel")["payload"]["binding"], "EXACT")
        self.refused("wrong_run", read, name, run=run, job="os-kernel-retry")
        self.refused("wrong_run", read, name, run={**run, "repository": {"full_name": "example/synthetic"}})
        self.refused("wrong_run", read, name, {**DIAGNOSTICS, "repository": "example/synthetic"}, run=run)
        self.assertEqual(read("fzkml/ci-run-1.0.0", run=run, job="validate")["payload"]["binding"], "PARTIAL")
        self.refused("malformed_output", read, name, run=None, job="os-kernel")

    def test_placeholders_are_missing_not_values(self) -> None:
        for body in ({**JOURNAL, "workflow_run": "local"}, {**JOURNAL, "workflow_run": "0"}, {**JOURNAL, "workflow_run": 101}):
            payload = read("fzkml/ci-run-1.0.0", body)["payload"]
            self.assertIsNone(payload["run_id"])
            self.assertEqual(payload["binding"], "PARTIAL")
        self.assertIsNone(read(EV, {**EVIDENCE, "source_revision": "unknown"})["payload"]["tested_commit"])

    def test_bad_bytes(self) -> None:
        for data, code in ((b"\xff", "malformed_output"), (b"{", "malformed_output"), (b"[]", "malformed_output"),
                           (b"[" * 100_000, "malformed_output"), (b'{"version": NaN}', "malformed_output"),
                           (b'{"version": 1, "version": 1}', "duplicate_key"), (b" " * (1 << 20) + b"{}", "too_large")):
            self.refused(code, read, "fzkml/ci-run-1.0.0", data)
        self.refused("unknown_format", read, "fzkml/ci-run-1.0.0", {**JOURNAL, "version": 2})
        self.refused("unknown_format", read, "fzkml/evidence-gates-1.0.0", {**GATES, "schema_version": "2.0.0"})
        self.refused("unknown_format", read, "fzkml/research-outcome-1", {**OUTCOME, "version": 2})
        self.refused("unknown_format", read, EV, {**EVIDENCE, "schema_version": "2.0.0"})
        self.refused("unknown_format", read, "fzkml-os/ci-diagnostics", {**DIAGNOSTICS, "record_kind": "other"})
        self.refused("unknown_format", core_outputs.read_output, EV, b"{}", created_at="2030-01-02T00:00:00Z")
        for name, body in SAMPLES.items():
            for key in body:
                if key in ("seconds", "limitations", "ref", "event", "workflow", "runner_os", "runner_arch", "started_utc", "trust",
                           "created_utc", "claims", "source_ref", "machine", "upload", "records", "kernel_records", "rows", "cells",
                           "min_records", "command"):
                    continue  # Not read, or optional.
                less = {field: value for field, value in body.items() if field != key}
                self.refused("malformed_output", read, name, less)

    def test_secrets_are_refused_and_free_text_is_dropped(self) -> None:
        secret = "ghp_" + "A" * 36
        self.refused("secret_marker", read, EV, {**EVIDENCE, "name": secret})
        dropped = {**EVIDENCE, "expected_outcome": "fail", "outcome": "fail", "panic": {"detected": True, "message": secret}}
        self.assertNotIn(secret, str(read(EV, dropped)))
        self.assertNotIn("/home/synthetic", str(read(EV)))


class Core(ContractTest):
    def test_unfinished_repetitions_do_not_pass(self) -> None:
        states = ["completed", "failed", "timed-out", "cancelled", "not-started", "running", "not-run", "skipped", "inconclusive"]
        body = {**JOURNAL, "repetitions": [{"index": i, "status": state, "seconds": None} for i, state in enumerate(states)]}
        self.assertEqual(list(outcomes(read("fzkml/ci-run-1.0.0", body)).values()), ["PASS", "FAIL", "FAIL"] + ["SKIP"] * 6)

    def test_a_gate_passes_when_it_ends_as_expected(self) -> None:
        changed = [{**GATES["gates"][0], "observed": "failed"}, GATES["gates"][1]]
        self.assertEqual(outcomes(read("fzkml/evidence-gates-1.0.0", {**GATES, "gates": changed})),
                         {"gate:116:synthetic-pass": "FAIL", "gate:117:synthetic-rejection": "PASS"})

    def test_repeated_ids(self) -> None:
        one = GATES["gates"][0]
        self.refused("duplicate_result", read, "fzkml/evidence-gates-1.0.0", {**GATES, "gates": [one, one]})
        self.refused("conflicting_result", read, "fzkml/evidence-gates-1.0.0", {**GATES, "gates": [one, {**one, "observed": "failed"}]})

    def test_a_dirty_tree_is_said(self) -> None:
        self.assertIs(read("fzkml/evidence-gates-1.0.0", {**GATES, "source_dirty": True})["payload"]["clean_tree"], False)
        self.refused("malformed_output", read, "fzkml/evidence-gates-1.0.0", {**GATES, "source_dirty": 0})

    def test_withheld_evidence_is_a_state(self) -> None:
        self.assertEqual(read("fzkml/research-outcome-1")["payload"]["states"],
                         ["computation_completed", "journal_valid", "publication_withheld_not_approved"])


class Os(ContractTest):
    def test_a_stub_is_never_a_kernel(self) -> None:
        kernel, stub = (set(outcomes(read(EV, {**EVIDENCE, "payload": payload}))) for payload in ("kernel", "test-stub"))
        self.assertFalse(kernel & stub)
        self.refused("malformed_output", read, EV, {**EVIDENCE, "payload": "other"})

    def test_expected_rejection_passes(self) -> None:
        body = {**EVIDENCE, "outcome": "fail", "expected_outcome": "fail", "tests": []}
        self.assertEqual(outcomes(read(EV, body)), {"boot:kernel:synthetic-suite": "PASS"})
        self.assertEqual(outcomes(read(EV, {**body, "expected_outcome": "pass"})), {"boot:kernel:synthetic-suite": "FAIL"})

    def test_a_pass_that_contradicts_itself(self) -> None:
        bad = [{"name": "ktest.synthetic.one", "outcome": "fail"}]
        for change in ({"tests": bad}, {"panic": {"detected": True, "message": None}}, {"exit": {**EVIDENCE["exit"], "timed_out": True}}):
            self.refused("contradictory_output", read, EV, {**EVIDENCE, **change})
        self.assertEqual(outcomes(read(EV, {**EVIDENCE, "outcome": "fail", "tests": bad}))["test:kernel:synthetic-suite:ktest.synthetic.one"], "FAIL")

    def test_files_and_command(self) -> None:
        payload = read(EV)["payload"]
        self.assertEqual([item["role"] for item in payload["files"]], ["firmware:ovmf:code", "kernel", "serial-log"])
        other = read(EV, {**EVIDENCE, "command": ["qemu-synthetic"]})["payload"]
        self.assertNotEqual(payload["reproduction"], other["reproduction"])
        for command in ("qemu", [1]):
            self.refused("malformed_output", read, EV, {**EVIDENCE, "command": command})
        for digest in (ONE[:-1], ONE.replace("1", "A"), None):
            self.refused("malformed_output", read, EV, {**EVIDENCE, "serial": {**EVIDENCE["serial"], "sha256": digest}})
        loose = {**EVIDENCE, "firmware": {**EVIDENCE["firmware"], "pinned": False}}
        self.assertIn("firmware_not_pinned", read(EV, loose)["payload"]["states"])

    def test_a_green_lane_without_evidence_is_no_pass(self) -> None:
        name = "fzkml-os/test-matrix-result"
        self.assertEqual(outcomes(read(name)), {"lane:test-matrix": "SKIP"})
        self.assertEqual(outcomes(read(name, {**MATRIX, "result": "ok", "filled_cells": 1})), {"lane:test-matrix": "PASS"})
        self.assertEqual(outcomes(read(name, {**MATRIX, "result": "stale"})), {"lane:test-matrix": "FAIL"})
        for change in ({"result": "ok"}, {"filled_cells": 1}):
            self.refused("contradictory_output", read, name, {**MATRIX, **change})
        self.refused("unknown_format", read, name, {**MATRIX, "result": "fine"})

    def test_runner_image_needs_both_parts(self) -> None:
        self.assertEqual(read("fzkml-os/ci-diagnostics")["payload"]["runner_image"], "ubuntu24-20300101.1")
        self.assertIsNone(read("fzkml-os/ci-diagnostics", {**DIAGNOSTICS, "image_version": None})["payload"]["runner_image"])
        # The boot harness writes both in one string, or null outside CI.
        for text, image in (("ubuntu24 20300101.1", "ubuntu24-20300101.1"), ("ubuntu24", None), (None, None), ("a b c", None)):
            body = {**EVIDENCE, "environment": {**EVIDENCE["environment"], "runner_image": text}}
            self.assertEqual(read(EV, body)["payload"]["runner_image"], image)


class Drift(ContractTest):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q")
        (self.repo / ".github/workflows").mkdir(parents=True)
        (self.repo / ".github/workflows/a.yml").write_text("a")
        (self.repo / ".github/workflows/b.yml").write_text("b")
        self.git("add", ".")
        self.git("-c", "user.name=synthetic", "-c", "user.email=s@example.invalid", "commit", "-qm", "synthetic")

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True, text=True).stdout.strip()

    def test_changed_and_uncovered(self) -> None:
        path = ".github/workflows/a.yml"
        blob = self.git("rev-parse", f"HEAD:{path}")
        contract = {"workflow": {"path": path, "blob": blob}, "called": []}
        self.assertEqual(core_outputs.uncovered([contract], self.repo), [".github/workflows/b.yml"])
        self.assertEqual(core_outputs.changed([contract["workflow"]], self.repo), [])
        other = {"path": path, "blob": "0" * 40}
        self.assertEqual(core_outputs.changed([other, {"path": "gone", "blob": blob}], self.repo), [path, "gone"])
        self.refused("source_unavailable", core_outputs.uncovered, [], self.repo, "absent")


if __name__ == "__main__":
    unittest.main()
