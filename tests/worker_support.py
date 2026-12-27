"""A scripted backend. It never executes a command: a test function writes the output."""

import hashlib
import tempfile
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from broker_support import BrokerWorld, ceiling
from fzkml_common import Record, parse_time, seal, sha256
from support import copy, digest, encode, note
from trust_boundary import Principal
from trust_support import LATER, T0, T1
from worker import Destroyed, Exit, Outcome, Runner, Started, profiles

IMAGE = digest("9")
SOURCE = b"synthetic source\n"
SMALL = {
    "cpu_millis": 1000, "cpu_seconds": 60, "memory_bytes": 1 << 28, "open_files": 64, "output_bytes": 4096,
    "output_files": 4, "pids": 4, "scratch_bytes": 1 << 20, "wall_seconds": 60,
}
USAGE = {"cpu_seconds": 1, "memory_bytes": 1 << 20, "pids": 1, "scratch_bytes": 0, "wall_seconds": 1}
Script = Callable[[Path, Callable[[], None]], Any]


def report(workspace: Path, step: Callable[[], None]) -> None:
    step()
    (workspace / "scratch" / "temporary").write_bytes(b"x")
    (workspace / "output" / "report.json").write_bytes(encode(note("done")))


class MockBackend:
    boundary = "mock"

    def __init__(self, script: Script = report, **observed: Any) -> None:
        self.script = script
        self.observed = observed
        self.clean = True
        self.instances = 0
        self.code = 0
        self.usage = dict(USAGE)
        self.calls: list[str] = []
        self.meddle: Callable[[dict[str, Any]], object] = lambda settings: None

    def start(self, settings: dict[str, Any], workspace: Path) -> Started:
        self.calls.append("start")
        self.meddle(settings)
        self.instances += 1
        # The workspace is new for every run, so its name makes the identity new as well.
        name = hashlib.sha256(f"{workspace.name}:{self.instances}".encode()).hexdigest()[:32]
        return Started(name, {**copy(settings), "boundary": "mock", **self.observed})

    def run(self, settings: dict[str, Any], workspace: Path, step: Callable[[], None]) -> Exit:
        self.calls.append("run")
        self.script(workspace, step)
        self.meddle(settings)
        return Exit(self.code, self.usage)

    def destroy(self, workspace: Path) -> Destroyed:
        self.calls.append("destroy")
        return Destroyed(0 if self.clean else 1, 0, 0, 0)


class WorkerWorld(BrokerWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:", directory: str | None = None) -> None:
        super().__init__(store, ledger)
        self.authority.enroll(
            Principal("governance:images", "governance", frozenset({"image_signer"}), "org-i", LATER),
            "images", b"images".ljust(32, b"-"), LATER,
        )
        self.temporary = None if directory else tempfile.TemporaryDirectory()
        self.directory = Path(directory or self.temporary.name) / "worker"  # type: ignore[union-attr]
        self.time = T1
        self.backend = MockBackend()
        self.runner = self.make_runner()

    def make_runner(self) -> Runner:
        return Runner(self.broker, self.backend, self.directory, lambda: self.time)

    def close(self) -> None:
        super().close()
        if self.temporary:
            self.temporary.cleanup()

    def pass_time(self, seconds: int) -> None:
        self.time = (parse_time(self.time) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def image(self, who: str = "images", role: str = "image_signer", **changes: Any) -> Any:
        return self.speak(who, "worker.image", {
            "name": "synthetic/worker", "digest": IMAGE, "profiles": sorted(profiles()),
            "sbom_digest": digest("1"), "provenance_digest": digest("2"), "expires_at": LATER, **changes,
        }, role)

    def host(self, **changes: Any) -> Record:
        """A made-up host. No such machine exists."""
        names = ("firmware", "kernel", "hypervisor", "vmm", "backend", "guest_image")
        payload = {
            "schema_version": "1.0.0", "candidate": "kvm_microvm_bare_metal", "boundary": "microvm",
            "components": [
                {"name": name, "version": "synthetic-1", "digest": IMAGE if name == "guest_image" else digest(str(number))}
                for number, name in enumerate(names)
            ],
            "profiles": ["testing"], "measurements": digest("e"), **changes,
        }
        return seal(
            kind="worker.host", subject_id="synthetic:host", payload=payload, purpose="evidence",
            actor={"id": "test:producer", "role": "producer"}, policy_epoch=self.store.epoch, created_at=T0,
        )

    def job(self, files: dict[str, bytes] | None = None, **changes: Any) -> Record:
        profile = changes.get("profile", "testing")
        payload = {
            "schema_version": "1.0.0", "profile": profile, "command": profiles()[profile]["commands"][0],
            "image": IMAGE,
            "inputs": [
                {"name": name, "digest": sha256(data), "size": len(data)}
                for name, data in (files or {"source.txt": SOURCE}).items()
            ],
            "outputs": [{"name": "report.json", "kind": "common.note", "max_bytes": 4096}],
            "limits": SMALL, **changes,
        }
        return seal(
            kind="worker.job", subject_id="synthetic:job", payload=payload, purpose="synthetic_test",
            actor={"id": "agent:writer", "role": "specialist"}, policy_epoch=self.store.epoch, created_at=T0,
        )

    def decide(self, job: Record, lease: str | None = None, **amounts: int) -> Record:
        """A broker decision that allows exactly this job."""
        lease = lease or self.lease(operations=["run_worker"], worker_profile=job["payload"]["profile"])
        return self.act(lease, operation="run_worker", paths=[], subject=job["envelope"]["digest"],
                        ceiling=ceiling(**{"cpu_seconds": 60, "output_bytes": 4096, **amounts})).receipt

    def go(self, job: Record | None = None, image: Any = None, inputs: dict[str, bytes] | None = None,
           decision: Record | None = None) -> Outcome:
        job = job or self.job(inputs)
        return self.runner.run(
            job, image or self.image(), inputs or {"source.txt": SOURCE}, decision or self.decide(job)
        )
