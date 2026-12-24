"""Run one job in one worker: check, start, verify, run, collect, destroy.

Only a mock backend is accepted. Running real input needs an independently reviewed
containment boundary and a change to this file.
"""

import os
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Protocol

from broker import Broker, Grant
from fzkml_common import ContractError, Record, load, parse_time, reference, seal, sha256

from .config import Settings, plan, settings_digest, verify_started
from .workspace import Workspaces

RUN = "worker.run"
IMAGE = "worker.image"
_USAGE = ("cpu_seconds", "memory_bytes", "pids", "scratch_bytes", "wall_seconds")
_ENDED_AS = {
    "lease_ended": "CANCELLED", "revoked": "CANCELLED", "stopped": "CANCELLED",
    "stale_policy_epoch": "CANCELLED", "lease_expired": "TIMED_OUT", "time_exceeded": "TIMED_OUT",
    "limit_exceeded": "LIMIT_EXCEEDED",
}


@dataclass(frozen=True)
class Exit:
    """What a backend reports when the command stops."""

    code: int
    usage: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_USAGE, 0))


class Backend(Protocol):
    boundary: str

    def start(self, settings: Settings, workspace: Path) -> Any:
        """Start an idle worker over ``workspace`` and report its real settings."""

    def run(self, settings: Settings, workspace: Path, step: Callable[[], None]) -> Exit:
        """Run the command. Call ``step`` often; if it raises, kill the command and let it pass."""

    def destroy(self, workspace: Path) -> bool:
        """Stop everything. True only if no process, mount or device is left. Safe to repeat."""


@dataclass(frozen=True)
class Outcome:
    record: Record
    outputs: Mapping[str, bytes]
    """Empty unless the run succeeded and was cleaned up. Always untrusted content."""

    @property
    def state(self) -> str:
        return str(self.record["payload"]["state"])

    @property
    def reason(self) -> str:
        return str(self.record["payload"]["reason"])


class Runner:
    def __init__(
        self, broker: Broker, backend: Backend, directory: Path, clock: Callable[[], str]
    ) -> None:
        if backend.boundary != "mock":
            raise ContractError("execution_disabled")
        self.broker = broker
        self.store = broker.store
        self.records = broker.store.records
        self.backend = backend
        self.clock = clock
        self.workspaces = Workspaces(directory, self.store.instance)

    def run(self, job: Record, image: Any, inputs: Mapping[str, bytes], decision: Record) -> Outcome:
        """Refusals before the decision is spent raise. After that every outcome is recorded."""
        self.store.refuse_nested()
        if self.workspaces.leftovers() or self._open_runs():
            raise ContractError("slot_unclean")
        now = self.clock()
        settings = plan(job, self._image(image, now))
        self._check_inputs(job["payload"], inputs)
        wanted = job["payload"]
        grant = self.broker.redeem(
            decision, operation="run_worker", subject=job["envelope"]["digest"], now=now
        )
        run = self._write(None, "STARTING", "decision_redeemed", {
            "job": job["envelope"]["digest"], "decision": decision["envelope"]["digest"],
            "lease": grant.lease_id, "profile": wanted["profile"],
        }, job, decision)
        workspace = self.workspaces.directory / run["envelope"]["subject"]["id"].rsplit(":", 1)[1]
        outputs: dict[str, bytes] = {}
        found: dict[str, Any] = {}
        state, reason = "INTERRUPTED", "interrupted"
        try:
            self._within(wanted, grant, now)
            self._prepare(workspace, inputs)
            observed = self.backend.start(settings, workspace)
            verify_started(settings, observed)
            if observed["boundary"] != "mock":
                raise ContractError("execution_disabled")
            found = {"boundary": observed["boundary"], "settings": settings_digest(observed)}
            run = self._write(run, "RUNNING", "worker_verified", found)
            ended = self.backend.run(settings, workspace, lambda: self._step(grant))
            self._step(grant)
            found["usage"] = {name: int(ended.usage[name]) for name in _USAGE}
            self._check_usage(wanted["limits"], found["usage"])
            if ended.code != 0:
                raise ContractError("nonzero_exit")
            outputs = self._collect(workspace, wanted)
            self._check_unchanged(workspace, inputs)
            state, reason = "SUCCEEDED", "output_accepted"
        except ContractError as error:
            reason = error.code
            started = run["payload"]["state"] == "RUNNING"
            state = _ENDED_AS.get(reason, "FAILED" if started else "REFUSED")
        except Exception:  # a backend may fail in any way, and none of them is a success
            state, reason = "FAILED", "backend_failed"
        finally:
            # Also reached when the process is being interrupted, which then continues.
            clean = self._destroy(workspace)
            if not clean:
                state, reason = "FAILED", "teardown_failed"
            run = self._write(run, state, reason, {
                **found, "teardown": "CLEAN" if clean else "UNCLEAN",
                "outputs": self._listed(wanted, outputs) if state == "SUCCEEDED" else [],
            })
        return Outcome(run, outputs if state == "SUCCEEDED" else {})

    def recover(self) -> list[str]:
        """After a crash or a failed teardown: destroy what is left, then close open runs.

        Raises, and keeps the runner blocked, if something still cannot be removed.
        """
        self.store.refuse_nested()
        for path in self.workspaces.leftovers():
            if not self._destroy(path):
                raise ContractError("teardown_failed")
        closed = []
        for run in self._open_runs():
            pending = run["payload"]["state"] in ("STARTING", "RUNNING")
            self._write(
                run, "INTERRUPTED" if pending else run["payload"]["state"],
                "interrupted" if pending else "recovered", {"teardown": "CLEAN"},
            )
            closed.append(run["envelope"]["subject"]["id"])
        return closed

    # Checks

    def _image(self, statement: Any, now: str) -> dict[str, Any]:
        signer = self.broker.authority.verify(statement, kind=IMAGE, role="image_signer", now=now)
        if signer.plane != "governance":
            raise ContractError("issuer_outside_governance")
        image: dict[str, Any] = statement["record"]["payload"]
        if now >= image["expires_at"]:
            raise ContractError("image_expired")
        if statement["record"]["envelope"]["policy_epoch"] != self.store.epoch:
            raise ContractError("stale_policy_epoch")
        return image

    @staticmethod
    def _check_inputs(job: dict[str, Any], inputs: Mapping[str, bytes]) -> None:
        listed = {item["name"]: (item["digest"], item["size"]) for item in job["inputs"]}
        if listed != {name: (sha256(data), len(data)) for name, data in inputs.items()}:
            raise ContractError("input_mismatch")

    @staticmethod
    def _within(job: dict[str, Any], grant: Grant, now: str) -> None:
        limits = job["limits"]
        if grant.lease["worker_profile"] != job["profile"]:
            raise ContractError("worker_profile_mismatch")
        if any(limits[unit] > grant.ceiling[unit] for unit in ("cpu_seconds", "output_bytes")):
            raise ContractError("exceeds_grant")
        end = parse_time(now) + timedelta(seconds=limits["wall_seconds"])
        if end > parse_time(grant.lease["expires_at"]):
            raise ContractError("exceeds_grant", "wall_seconds")

    def _step(self, grant: Grant) -> None:
        self.broker.require_live(grant.lease_id, self.clock())

    @staticmethod
    def _check_usage(limits: dict[str, int], usage: dict[str, int]) -> None:
        if usage["wall_seconds"] > limits["wall_seconds"]:
            raise ContractError("time_exceeded")
        if any(usage[name] > limits[name] for name in _USAGE):
            raise ContractError("limit_exceeded")

    # Files

    def _prepare(self, workspace: Path, inputs: Mapping[str, bytes]) -> None:
        self.workspaces.create(workspace.name)
        for name in ("input", "output", "scratch"):
            (workspace / name).mkdir(mode=0o700)
        for name, data in inputs.items():
            path = workspace / "input" / name
            path.write_bytes(data)
            path.chmod(0o444)
        (workspace / "input").chmod(0o555)

    def _collect(self, workspace: Path, job: dict[str, Any]) -> dict[str, bytes]:
        """Read only the declared files, and refuse the whole run for anything else."""
        declared = {item["name"]: item for item in job["outputs"]}
        entries = []
        with os.scandir(workspace / "output") as listing:
            for entry in listing:
                entries.append(entry.name)
                if len(entries) > len(declared) or entry.name not in declared:
                    raise ContractError("unexpected_output")
        if set(entries) != set(declared):
            raise ContractError("missing_output")
        outputs = {}
        for name in sorted(entries):
            limit = declared[name]["max_bytes"]
            data = _read_plain(workspace / "output" / name, limit)
            kind = declared[name]["kind"]
            if kind is not None and load(data)["envelope"]["kind"] != kind:
                raise ContractError("unexpected_output", "kind")
            outputs[name] = data
        return outputs

    @staticmethod
    def _check_unchanged(workspace: Path, inputs: Mapping[str, bytes]) -> None:
        directory = workspace / "input"
        if sorted(os.listdir(directory)) != sorted(inputs) or any(
            _read_plain(directory / name, len(data)) != data for name, data in inputs.items()
        ):
            raise ContractError("source_modified")

    def _destroy(self, workspace: Path) -> bool:
        try:
            stopped = self.backend.destroy(workspace) is True
            # While something may still run, deleting under it proves nothing.
            if stopped:
                self.workspaces.remove(workspace)
            return stopped and not os.path.lexists(workspace)
        except Exception:  # any doubt about teardown must block the runner
            return False

    # Records

    def _open_runs(self) -> list[Record]:
        latest = {run["envelope"]["subject"]["id"]: run for run in self.records.history(RUN)}
        return [run for run in latest.values() if run["payload"]["teardown"] != "CLEAN"]

    @staticmethod
    def _listed(job: dict[str, Any], outputs: Mapping[str, bytes]) -> list[dict[str, Any]]:
        return [
            {"name": item["name"], "kind": item["kind"], "digest": sha256(outputs[item["name"]]),
             "size": len(outputs[item["name"]])}
            for item in job["outputs"]
        ]

    def _write(
        self, previous: Record | None, state: str, reason: str, changes: dict[str, Any], *inputs: Record
    ) -> Record:
        base = previous["payload"] if previous else {
            "schema_version": "1.0.0", "boundary": None, "settings": None, "usage": None,
            "outputs": [], "teardown": "PENDING",
        }
        # One decision allows one run, so its digest names the run.
        subject = previous["envelope"]["subject"]["id"] if previous else (
            "worker:run:" + changes["decision"].removeprefix("sha256:")
        )
        outcome = {"SUCCEEDED": "PASS", "STARTING": "NOT_APPLICABLE", "RUNNING": "NOT_APPLICABLE"}
        record = seal(
            kind=RUN,
            subject_id=subject,
            payload={**base, **changes, "state": state, "reason": reason},
            purpose="evidence",
            actor={"id": "worker:runner", "role": "runner"},
            policy_epoch=self.records.epoch,
            created_at=self.clock(),
            inputs=[reference("job", inputs[0]), reference("decision", inputs[1])] if inputs else [],
            outcome=outcome.get(state, "FAIL"),
            reasons=[reason],
            invalidated_by=["image_revoked", "input_changed", "profile_changed"],
            previous=previous,
        )
        self.records.append(record)
        return record


def _read_plain(path: Path, limit: int) -> bytes:
    """Read a regular, unshared file of at most ``limit`` bytes. Never follows a link."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ContractError("unexpected_output", "not a plain file") from None
    about = os.fstat(handle)
    if not stat.S_ISREG(about.st_mode) or about.st_nlink != 1:
        os.close(handle)
        raise ContractError("unexpected_output", "not a plain file")
    with os.fdopen(handle, "rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ContractError("output_too_large")
    return data
