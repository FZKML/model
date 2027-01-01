"""Worker settings, lifecycle, output channel and teardown, on a mock backend (#21)."""

import contextlib
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from broker_support import AGENTS
from fzkml_common import ContractError
from fzkml_common.schema import ROOT, schemas
from support import ContractTest, copy, digest, encode, note, reseal
from trust_boundary import Principal
from trust_support import LATER, T1
from worker import Runner, Workspaces, plan, profiles, verify_started
from worker_support import IMAGE, SMALL, SOURCE, MockBackend, WorkerWorld, report


class Worker(ContractTest):
    def setUp(self) -> None:
        self.world = WorkerWorld()
        self.addCleanup(self.world.close)
        self.backend = self.world.backend

    def ends(self, state: str, reason: str, **options: Any) -> None:
        """The run ends this way, returns nothing, and leaves nothing behind."""
        outcome = self.world.go(**options)
        self.assertEqual((outcome.state, outcome.reason), (state, reason))
        self.assertEqual((dict(outcome.outputs), outcome.record["payload"]["outputs"]), ({}, []))
        self.assertEqual(self.world.runner.workspaces.leftovers(), [])


class Settings(Worker):
    def setUp(self) -> None:
        super().setUp()
        self.planned = plan(self.world.job(), self.world.image()["record"]["payload"])

    def test_plan_grants_nothing_extra(self) -> None:
        planned = self.planned
        self.assertEqual(
            (planned["network"], planned["devices"], planned["host_sockets"], planned["privileged"],
             planned["root_filesystem"], planned["environment"]),
            ("none", [], 0, False, "read_only", ["HOME", "LANG", "PATH", "TMPDIR"]),
        )
        writable = {item["target"] for item in planned["mounts"] if item["access"] != "read_only"}
        self.assertEqual(writable, {"/output", "/scratch"})

    def test_a_job_cannot_ask_for_more(self) -> None:
        for name in ("network", "devices", "environment", "host_sockets", "privileged", "mounts", "arguments"):
            with self.subTest(name):
                self.refused("unknown_field", self.world.job, **{name: ["x"]})
        writable = self.world.job()["payload"]["inputs"]
        self.refused("unknown_field", self.world.job, inputs=[{**writable[0], "access": "read_write"}])
        for name in ("../escape", "/etc/passwd", ".hidden", "a/b", "A.txt"):
            self.refused("schema_violation", self.world.job, inputs=[{**writable[0], "name": name}])

    def test_limits(self) -> None:
        image = self.world.image()["record"]["payload"]
        for name, profile in profiles().items():
            for limit, value in profile["limits"].items():
                with self.subTest((name, limit)):
                    job = self.world.job(profile=name, limits={**SMALL, limit: value + 1})
                    self.refused("limit_too_high", plan, job, image)
        two = [{"name": f"{name}.json", "kind": None, "max_bytes": 4000} for name in "ab"]
        self.refused("limit_too_high", plan, self.world.job(outputs=two), image)
        self.refused("limit_too_high", plan, self.world.job(
            outputs=[{**item, "max_bytes": 1} for item in two], limits={**SMALL, "output_files": 1}), image)

    def test_unknown_profile_command_and_duplicates(self) -> None:
        image = self.world.image()["record"]["payload"]
        changed = copy(self.world.job())
        changed["payload"]["profile"] = "anything"
        self.refused("unknown_profile", plan, reseal(changed), image)
        self.refused("unknown_profile", plan, self.world.job(command="shell"), image)
        output = self.world.job()["payload"]["outputs"][0]
        self.refused("duplicate_name", plan, self.world.job(outputs=[output, {**output, "max_bytes": 1}]), image)
        self.refused("wrong_record_kind", plan, note(), image)

    def test_started_worker_must_match(self) -> None:
        mounts = self.planned["mounts"]
        for code, change in (
            ("image_mismatch", {"image": digest("8")}), ("image_mismatch", {"command": "shell"}),
            ("network_present", {"network": "present"}), ("host_socket_present", {"host_sockets": 1}),
            ("credentials_present", {"environment": ["PATH", "SYNTHETIC_TOKEN"]}),
            ("unapproved_device", {"devices": ["kvm"]}), ("privileged", {"privileged": True}),
            ("root_writable", {"root_filesystem": "read_write"}),
            ("writable_source", {"mounts": [{**mounts[0], "access": "read_write"}, *mounts[1:]]}),
            ("unexpected_mount", {"mounts": [*mounts, {"target": "/host", "digest": None, "access": "read_only"}]}),
            ("unexpected_mount", {"mounts": [{**mounts[0], "digest": digest("7")}, *mounts[1:]]}),
            ("unexpected_mount", {"mounts": mounts[1:]}), ("unexpected_mount", {"mounts": [*mounts, mounts[0]]}),
            ("scratch_not_empty", {"scratch_entries": 1}),
            ("limit_not_applied", {"limits": {**SMALL, "pids": SMALL["pids"] + 1}}),
            ("unknown_field", {"note": "fine"}),
        ):
            with self.subTest((code, change)):
                self.refused(code, verify_started, self.planned, {**self.planned, **change})
        verify_started(self.planned, {**self.planned, "boundary": "mock"})

    def test_refused_at_startup_never_runs(self) -> None:
        self.backend.observed = {"network": "present"}
        self.ends("REFUSED", "network_present")
        self.assertEqual(self.backend.calls, ["start", "destroy"])

    def test_profiles_cover_each_kind_of_job(self) -> None:
        self.assertEqual(
            set(profiles()), {"document_parsing", "compilation", "testing", "proof_checking", "emulation"}
        )


class Execution(Worker):
    def test_uses_the_validated_input_snapshot(self) -> None:
        files = {"source.txt": SOURCE}
        job = self.world.job(files)
        decision = self.world.decide(job)

        def redeem(*args: Any, **kwargs: Any) -> Any:
            grant = real_redeem(*args, **kwargs)
            files["source.txt"] = b"unrelated synthetic bytes"
            return grant

        real_redeem = self.world.broker.redeem
        real_script = self.backend.script
        observed = []

        def capture(workspace: Path, step: Callable[[], None]) -> None:
            observed.append((workspace / "input" / "source.txt").read_bytes())
            real_script(workspace, step)

        self.backend.script = capture
        with patch.object(self.world.broker, "redeem", side_effect=redeem):
            outcome = self.world.go(job, inputs=files, decision=decision)
        self.assertEqual(outcome.state, "SUCCEEDED")
        self.assertEqual(observed, [SOURCE])
        self.assertNotEqual(files["source.txt"], SOURCE)

    def test_refuses_a_mutable_buffer_before_start(self) -> None:
        self.refused("input_mismatch", self.world.go, self.world.job(), inputs={"source.txt": bytearray(SOURCE)})
        self.assertEqual(self.backend.calls, [])

    def test_modified_input_at_start_never_runs(self) -> None:
        def start(settings: Any, workspace: Path) -> Any:
            result = real_start(settings, workspace)
            source = workspace / "input" / "source.txt"
            source.chmod(0o644)
            source.write_bytes(b"x" * len(SOURCE))
            return result

        real_start = self.backend.start
        with patch.object(self.backend, "start", side_effect=start):
            self.ends("REFUSED", "source_modified")
        self.assertEqual(self.backend.calls, ["start", "destroy"])

    def test_recorded_rust_and_python_checks(self) -> None:
        commands = []
        self.backend.meddle = lambda settings: commands.append(settings["command"])
        scenarios = (
            ("compilation", "build", "lib.rs", b"pub const VALUE: u8 = 1;\n"),
            ("compilation", "format_check", "lib.rs", b"pub const VALUE: u8 = 1;\n"),
            ("compilation", "lint", "module.py", b"VALUE = 1\n"),
            ("testing", "test", "test_value.py", b"assert 1 == 1\n"),
        )
        for profile, command, filename, data in scenarios:
            with self.subTest(profile=profile, command=command):
                files = {filename: data}
                outcome = self.world.go(self.world.job(files, profile=profile, command=command), inputs=files)
                self.assertEqual((outcome.state, outcome.record["payload"]["profile"]), ("SUCCEEDED", profile))
        self.assertEqual(self.backend.calls, ["start", "run", "destroy"] * len(scenarios))
        self.assertEqual(commands, [command for _, command, _, _ in scenarios for _ in range(2)])

    def test_build_approval_does_not_authorize_formatting(self) -> None:
        build = self.world.job(profile="compilation")
        decision = self.world.decide(build)
        formatting = self.world.job(profile="compilation", command="format_check")
        self.refused("resource_mismatch", self.world.go, formatting, decision=decision)
        self.refused("unknown_profile", self.world.go, self.world.job(profile="testing", command="lint"))
        self.assertEqual(self.backend.calls, [])

    def test_only_a_mock_is_accepted(self) -> None:
        for boundary in ("container", "microvm", "physical"):
            backend = MockBackend()
            backend.boundary = boundary
            self.refused("execution_disabled", Runner, self.world.broker, backend, self.world.directory, lambda: T1)
        self.backend.observed = {"boundary": "container"}
        self.ends("REFUSED", "execution_disabled")

    def test_a_mock_run_says_so(self) -> None:
        outcome = self.world.go()
        payload = outcome.record["payload"]
        self.assertEqual((outcome.state, payload["boundary"], payload["teardown"]), ("SUCCEEDED", "mock", "CLEAN"))
        self.assertEqual(outcome.outputs["report.json"], encode(note("done")))
        self.assertEqual(self.world.runner.workspaces.leftovers(), [])

    def test_image_identity(self) -> None:
        world = self.world
        self.refused("image_mismatch", world.go, image=world.image(digest=digest("8")))
        self.refused("image_mismatch", world.go, image=world.image(profiles=["compilation"]))
        self.refused("role_not_held", world.go, image=world.image("writer"))
        self.refused("image_expired", world.go, image=world.image(expires_at=T1))
        self.refused("schema_violation", world.go, image={"digest": IMAGE})
        world.authority.enroll(
            Principal("agent:images", "model", frozenset({"image_signer"}), "org-x", LATER),
            "planted", b"planted".ljust(32, b"-"), LATER,
        )
        self.refused("issuer_outside_governance", world.go, image=world.image("planted"))
        old = world.image()
        world.store.advance_epoch(world.ledger, "rotation")
        self.refused("stale_policy_epoch", world.go, image=old)
        image = world.image()
        world.store.revoke(image["record"]["envelope"]["digest"])
        self.refused("revoked", world.go, image=image)
        self.assertEqual(self.backend.calls, [])

    def test_exact_inputs(self) -> None:
        job = self.world.job()
        for inputs in ({"source.txt": b"other"}, {"wrong.txt": SOURCE}, {"source.txt": SOURCE, "more.txt": b""}):
            with self.subTest(sorted(inputs)):
                self.refused("input_mismatch", self.world.go, job, inputs=inputs)

    def test_decision_is_for_this_job_and_used_once(self) -> None:
        job = self.world.job()
        decision = self.world.decide(job)
        self.refused("resource_mismatch", self.world.go, self.world.job(limits={**SMALL, "pids": 1}), decision=decision)
        self.assertEqual(self.world.go(job, decision=decision).state, "SUCCEEDED")
        self.refused("capability_replayed", self.world.go, job, decision=decision)

    def test_grant_is_a_ceiling(self) -> None:
        job = self.world.job()
        self.ends("REFUSED", "exceeds_grant", job=job, decision=self.world.decide(job, cpu_seconds=59))
        self.ends("REFUSED", "exceeds_grant", job=job, decision=self.world.decide(job, output_bytes=1))
        lease = self.world.lease(operations=["run_worker"], worker_profile="compilation")
        self.ends("REFUSED", "worker_profile_mismatch", job=job, decision=self.world.decide(job, lease))
        lease = self.world.lease(operations=["run_worker"], worker_profile="testing", expires_at="2030-01-01T00:01:59Z")
        self.ends("REFUSED", "exceeds_grant", job=job, decision=self.world.decide(job, lease))

    def test_cancellation_stops_the_command(self) -> None:
        for name, stop, state, reason in (
            ("cancel", lambda lease: self.world.end(lease), "CANCELLED", "lease_ended"),
            ("time", lambda _: self.world.pass_time(3600), "TIMED_OUT", "lease_expired"),
            ("agent", lambda _: self.world.store.revoke(AGENTS["writer"].id), "CANCELLED", "revoked"),
        ):
            with self.subTest(name):
                lease = self.world.lease(operations=["run_worker"], worker_profile="testing")
                reached: list[str] = []

                def script(workspace: Path, step: Callable[[], None], lease: str = lease, stop: Any = stop) -> None:
                    report(workspace, step)
                    stop(lease)
                    step()
                    reached.append("continued")

                self.backend.script = script
                job = self.world.job()
                self.ends(state, reason, job=job, decision=self.world.decide(job, lease))
                self.assertEqual(reached, [])
                self.world.time = T1

    def test_stop_during_a_run(self) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            self.world.store.stop("incident:1")

        self.backend.script = script
        self.ends("CANCELLED", "stopped")

    def test_limits_seen_after_the_run(self) -> None:
        for name, state, reason in (
            ("wall_seconds", "TIMED_OUT", "time_exceeded"), ("memory_bytes", "LIMIT_EXCEEDED", "limit_exceeded"),
            ("pids", "LIMIT_EXCEEDED", "limit_exceeded"), ("scratch_bytes", "LIMIT_EXCEEDED", "limit_exceeded"),
            ("cpu_seconds", "LIMIT_EXCEEDED", "limit_exceeded"),
        ):
            with self.subTest(name):
                before = dict(self.backend.usage)
                self.backend.usage[name] = SMALL[name] + 1
                self.ends(state, reason)
                self.backend.usage = before

    def test_failures(self) -> None:
        self.backend.code = 1
        self.ends("FAILED", "nonzero_exit")
        self.backend.code = False  # Equal to 0, but not an exit code.
        self.ends("FAILED", "nonzero_exit")
        self.backend.code = 0
        self.backend.script = lambda workspace, step: 1 // 0
        self.ends("FAILED", "backend_failed")
        self.backend.usage = {}
        self.backend.script = report
        self.ends("FAILED", "backend_failed")


    def test_a_backend_cannot_change_the_plan_it_is_checked_against(self) -> None:
        def loosen(settings: dict[str, Any]) -> None:
            settings["environment"].append("SYNTHETIC_SECRET")
            settings["limits"]["pids"] *= 100

        self.backend.meddle = loosen
        self.ends("REFUSED", "credentials_present")
        self.assertNotIn("run", self.backend.calls)

        def only_limits(settings: dict[str, Any]) -> None:
            settings["limits"]["pids"] *= 100

        self.backend.meddle = only_limits
        self.ends("REFUSED", "limit_not_applied")
        # Honest at the start, and only then.
        self.backend.meddle = lambda settings: only_limits(settings) if "run" in self.backend.calls else None
        self.backend.usage["pids"] = SMALL["pids"] + 1
        self.ends("LIMIT_EXCEEDED", "limit_exceeded")

    def test_our_clock_decides_when_time_is_up(self) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            self.world.pass_time(SMALL["wall_seconds"] + 1)

        self.backend.script = script
        self.ends("TIMED_OUT", "time_exceeded")

    def test_impossible_usage_is_still_recorded(self) -> None:
        for value in (-1, 1 << 60, 60.9, True, None):
            with self.subTest(value):
                self.backend.usage["cpu_seconds"] = value  # type: ignore[assignment]
                self.ends("FAILED", "backend_failed")

    def test_a_backend_cannot_choose_what_the_record_says(self) -> None:
        for code in ("private_marker", "revoked", "Not a code"):
            with self.subTest(code):
                def script(workspace: Path, step: Callable[[], None], code: str = code) -> None:
                    raise ContractError(code)

                self.backend.script = script
                self.ends("FAILED", "backend_failed")

    def test_a_backend_cannot_hide_a_refused_step(self) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            self.world.pass_time(SMALL["wall_seconds"] + 1)
            with contextlib.suppress(ContractError):
                step()
            self.world.time = T1

        self.backend.script = script
        self.ends("TIMED_OUT", "time_exceeded")

    def test_a_revoked_or_negative_image(self) -> None:
        for outcome in ("DENY", "FAIL", "NO_DECISION"):
            image = self.world.speak(
                "images", "worker.image", self.world.image()["record"]["payload"], "image_signer", outcome=outcome)
            self.refused("image_negative", self.world.go, image=image)

        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            self.world.store.revoke(IMAGE)

        self.backend.script = script
        self.ends("CANCELLED", "revoked")
        self.refused("revoked", self.world.go)


class OutputChannel(Worker):
    def writes(self, code: str, write: Callable[[Path], object]) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            write(workspace)

        self.backend.script = script
        self.ends("FAILED", code)

    def test_unexpected_output(self) -> None:
        def replace(make: Callable[[Path], object]) -> Callable[[Path], object]:
            def write(workspace: Path) -> None:
                path = workspace / "output" / "report.json"
                path.unlink()
                make(path)
            return write

        outside = self.world.directory.parent / "outside.json"
        outside.write_bytes(encode(note("private")))
        for name, code, write in (
            ("extra file", "unexpected_output", lambda w: (w / "output" / "extra").write_bytes(b"")),
            ("many files", "unexpected_output", lambda w: [(w / "output" / str(n)).touch() for n in range(500)]),
            ("symlink", "unexpected_output", replace(lambda p: p.symlink_to(outside))),
            ("hard link", "unexpected_output", replace(lambda p: os.link(outside, p))),
            ("directory", "unexpected_output", replace(lambda p: p.mkdir())),
            ("pipe", "unexpected_output", replace(os.mkfifo)),
            ("missing", "missing_output", replace(lambda p: None)),
            ("too large", "output_too_large", replace(lambda p: p.write_bytes(b" " * 4097))),
            ("not a record", "malformed_json", replace(lambda p: p.write_bytes(b"{"))),
            ("changed record", "digest_mismatch", replace(
                lambda p: p.write_bytes(encode(note()).replace(b"hello", b"HELLO")))),
            ("another kind", "unexpected_output", replace(lambda p: p.write_bytes(encode(self.world.job())))),
        ):
            with self.subTest(name):
                self.writes(code, write)
        self.assertTrue(outside.exists())

    def test_a_linked_directory(self) -> None:
        host = self.world.directory.parent / "host"
        host.mkdir()
        (host / "report.json").write_bytes(encode(note("private")))
        (host / "source.txt").write_bytes(SOURCE)

        def link(name: str) -> Callable[[Path], object]:
            def write(workspace: Path) -> None:
                (workspace / name).rename(workspace / "moved")
                (workspace / name).symlink_to(host)
            return write

        for name in ("output", "input"):
            with self.subTest(name):
                self.writes("unexpected_output", link(name))
        self.assertTrue((host / "report.json").exists())

    def test_modified_input(self) -> None:
        def modify(workspace: Path) -> None:
            path = workspace / "input" / "source.txt"
            path.chmod(0o600)
            path.write_bytes(b"changed")

        self.writes("source_modified", modify)

        def add(workspace: Path) -> None:
            (workspace / "input").chmod(0o700)
            (workspace / "input" / "planted.txt").write_bytes(b"new")

        self.writes("source_modified", add)

    def test_output_without_a_kind_is_opaque(self) -> None:
        job = self.world.job(outputs=[{"name": "report.json", "kind": None, "max_bytes": 4096}])
        self.backend.script = lambda w, _: (w / "output" / "report.json").write_bytes(b"\x00raw")
        self.assertEqual(self.world.go(job).outputs["report.json"], b"\x00raw")


class Teardown(Worker):
    def test_locked_directories_are_removed(self) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            deep = workspace / "scratch" / "a" / "b"
            deep.mkdir(parents=True)
            (deep / "file").touch()
            (workspace / "scratch" / "link").symlink_to(self.world.directory.parent)
            deep.chmod(0)
            deep.parent.chmod(0)

        self.backend.script = script
        self.assertEqual(self.world.go().state, "SUCCEEDED")
        self.assertEqual(self.world.runner.workspaces.leftovers(), [])
        self.assertTrue(self.world.directory.parent.exists())

    def test_failed_teardown_withholds_output_and_blocks_the_runner(self) -> None:
        self.backend.clean = False
        outcome = self.world.go()
        self.assertEqual((outcome.state, outcome.reason, dict(outcome.outputs)), ("FAILED", "teardown_failed", {}))
        self.refused("slot_unclean", self.world.go)
        self.refused("teardown_failed", self.world.runner.recover)
        self.refused("slot_unclean", self.world.make_runner().run, self.world.job(), None, {}, note())
        self.backend.clean = True
        self.assertEqual(len(self.world.runner.recover()), 1)
        self.assertEqual(self.world.go().state, "SUCCEEDED")

    def test_a_missing_directory_does_not_prove_a_clean_worker(self) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            shutil.rmtree(workspace / "scratch")
            (workspace / "input").chmod(0o700)
            shutil.rmtree(workspace)

        self.backend.script = script
        self.backend.clean = False
        self.assertEqual(self.world.go().reason, "teardown_failed")
        self.assertEqual(self.world.runner.workspaces.leftovers(), [])
        self.refused("teardown_failed", self.world.runner.recover)
        elsewhere = self.world.directory.parent / "elsewhere"
        self.refused("directory_changed", Runner, self.world.broker, self.backend, elsewhere, lambda: T1)
        self.backend.clean = True
        self.assertEqual(len(self.world.runner.recover()), 1)
        Runner(self.world.broker, self.backend, elsewhere, lambda: T1)
        self.refused("slot_unclean", self.world.go)

    def test_one_runner_at_a_time(self) -> None:
        other = self.world.make_runner()

        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            self.refused("runner_busy", other.recover)
            self.refused("runner_busy", other.run, self.world.job(), None, {}, note())

        self.backend.script = script
        self.assertEqual(self.world.go().state, "SUCCEEDED")

    def test_interrupted_run(self) -> None:
        def script(workspace: Path, step: Callable[[], None]) -> None:
            report(workspace, step)
            raise KeyboardInterrupt

        self.backend.script = script
        with self.assertRaises(KeyboardInterrupt):
            self.world.go()
        last = self.world.store.records.history("worker.run")[-1]["payload"]
        self.assertEqual((last["state"], last["teardown"]), ("INTERRUPTED", "CLEAN"))
        self.assertEqual(self.world.runner.workspaces.leftovers(), [])

    def test_killed_process_leaves_nothing_reusable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = (f"{directory}/store", f"{directory}/ledger", directory)
            WorkerWorld(*paths).close()
            child = os.fork()
            if child == 0:
                world = WorkerWorld(*paths)
                world.backend.script = lambda workspace, step: os._exit(7)
                try:
                    world.go()
                finally:
                    os._exit(1)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 7)
            world = WorkerWorld(*paths)
            self.addCleanup(world.close)
            world.serial = 100
            self.assertEqual(len(world.runner.workspaces.leftovers()), 1)
            self.refused("slot_unclean", world.go)
            self.assertEqual(len(world.runner.recover()), 1)
            self.assertEqual(world.runner.workspaces.leftovers(), [])
            self.assertEqual(world.store.records.history("worker.run")[-1]["payload"]["state"], "INTERRUPTED")
            self.assertEqual(world.go().state, "SUCCEEDED")

    def test_workspaces_never_adopt_or_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "used").mkdir()
            (root / "used" / "file").touch()
            self.refused("directory_not_empty", Workspaces, root / "used", "one")
            spaces = Workspaces(root / "new", "one")
            self.refused("directory_not_ours", Workspaces, root / "new", "two")
            path = spaces.create("run")
            self.refused("workspace_reused", spaces.create, "run")
            self.refused("directory_not_ours", spaces.remove, root / "used")
            spaces.remove(path)
            self.assertEqual(spaces.leftovers(), [])


class Documents(Worker):
    def test_states_match_the_schema(self) -> None:
        text = (ROOT / "specs/worker/README.md").read_text()
        documented = set(re.findall(r"^\| `([A-Z_]+)` \|", text, re.M))
        self.assertEqual(documented, set(schemas()["worker/run-1.0.0.json"]["properties"]["state"]["enum"]))

    def test_profile_table_matches_the_file(self) -> None:
        text = (ROOT / "specs/worker/README.md").read_text()
        for name, item in profiles().items():
            limits = item["limits"]
            row = (
                f"| `{name}` | {limits['cpu_millis'] / 1000:g} | {limits['cpu_seconds']} | "
                f"{limits['memory_bytes'] / (1 << 30):g} | {limits['pids']} | {limits['scratch_bytes'] / (1 << 30):g} | "
                f"{limits['output_bytes'] >> 20} | {limits['wall_seconds']} |"
            )
            self.assertIn(row, text)
