"""Run one job in one worker: check, start, verify, run, collect, destroy.

Only a mock backend is accepted. Running real input needs an independently reviewed
containment boundary and a change to this file.
"""

import contextlib
import os
import re
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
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
    "executor_stalled": "TIMED_OUT", "limit_exceeded": "LIMIT_EXCEEDED",
}
_SETTLED_AS = {
    "SUCCEEDED": "completed", "CANCELLED": "cancelled", "TIMED_OUT": "cancelled", "INTERRUPTED": "interrupted",
}
_RESIDUE = ("processes", "mounts", "devices", "disks")
_INSTANCE = re.compile(r"[0-9a-f]{32}\Z")
_LARGEST = (1 << 53) - 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS worker_home (
  only INTEGER PRIMARY KEY CHECK (only = 1), directory TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS worker_unfinished (run TEXT PRIMARY KEY) STRICT;
"""


@dataclass(frozen=True)
class Exit:
    """What a backend reports when the command stops."""

    code: int
    usage: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_USAGE, 0))


@dataclass(frozen=True)
class Started:
    """A new worker: 32 hexadecimal characters no other worker ever had, and its real settings."""

    instance: str
    settings: Any


@dataclass(frozen=True)
class Destroyed:
    """What is left of the workers over one workspace, counted from outside. Clean means four zeros."""

    processes: int
    mounts: int
    devices: int
    disks: int


class Backend(Protocol):
    boundary: str

    def start(self, settings: Settings, workspace: Path) -> Started:
        """Start an idle worker over ``workspace`` and report what it really is."""

    def run(self, settings: Settings, workspace: Path, step: Callable[[], None]) -> Exit:
        """Run the command. Call ``step`` often; if it raises, kill the command and let it pass."""

    def destroy(self, workspace: Path) -> Destroyed:
        """Stop everything, then count what is left. Safe to repeat, and raise if in doubt."""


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
        self.home = str(directory.resolve())
        with self.store.transaction():
            known = self.store.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'worker_unfinished'").fetchone()
        self.store.db.executescript(_SCHEMA)
        with self.store.transaction():
            if not known:  # an older store: look at every run once
                self.store.db.executemany(
                    "INSERT OR IGNORE INTO worker_unfinished VALUES (?)",
                    [(run["envelope"]["subject"]["id"],) for run in self.records.history(RUN)],
                )
            # An open run may have left something in its own directory. Only recovery there closes it.
            if self._home() not in (None, self.home) and self._open_runs():
                raise ContractError("directory_changed")
            self.store.db.execute("INSERT OR REPLACE INTO worker_home VALUES (1, ?)", (self.home,))

    def run(self, job: Record, image: Any, inputs: Mapping[str, bytes], decision: Record) -> Outcome:
        """Refusals before the run is recorded raise. After that every outcome is recorded."""
        self.store.refuse_nested()
        with self.workspaces.exclusive():
            return self._run(job, image, inputs, decision)

    def _run(self, job: Record, image: Any, inputs: Mapping[str, bytes], decision: Record) -> Outcome:
        if self.workspaces.leftovers() or self._open_runs():
            raise ContractError("slot_unclean")
        now = self.clock()
        approved = self.check_image(image, now)
        settings = plan(job, approved)
        # Stage the same immutable bytes that were checked against the sealed job.
        inputs = dict(inputs)
        self._check_inputs(job["payload"], inputs)
        wanted = job["payload"]
        grant = self.broker.redeem(
            decision, operation="run_worker", subject=job["envelope"]["digest"], now=now,
            tracked=True,
        )
        try:
            with self.store.transaction():
                # Again, because a runner with another directory does not see our lock.
                if self._home() != self.home or self._open_runs():
                    raise ContractError("slot_unclean")
                run = self._write(None, "STARTING", "decision_redeemed", {
                    "job": job["envelope"]["digest"], "decision": decision["envelope"]["digest"],
                    "lease": grant.lease_id, "profile": wanted["profile"], "image": wanted["image"],
                }, job, decision)
        except Exception:
            self._never_began(grant.decision)
            raise
        workspace = self.workspaces.directory / _directory(run)
        outputs: dict[str, bytes] = {}
        found: dict[str, Any] = {}
        state, reason = "INTERRUPTED", "interrupted"
        deadline = parse_time(now) + timedelta(seconds=wanted["limits"]["wall_seconds"])
        refused: list[ContractError] = []

        def step() -> None:
            try:
                self._step(grant)
                self._not_revoked(image, approved)
                if parse_time(self.clock()) > deadline:
                    raise ContractError("time_exceeded")
            except ContractError as error:
                refused.append(error)
                raise

        def ask(call: Callable[..., Any], *more: Any) -> Any:
            """Call the backend with its own copy of the plan. Its error codes are not ours to repeat."""
            try:
                return call(deepcopy(settings), workspace, *more)
            except ContractError:
                raise (refused[0] if refused else ContractError("backend_failed")) from None

        try:
            self._within(wanted, grant, now)
            self._prepare(workspace, inputs)
            started = ask(self.backend.start)
            found = {"worker": self._new_instance(started)}
            observed = started.settings
            verify_started(settings, observed)
            if observed["boundary"] != "mock":
                raise ContractError("execution_disabled")
            step()
            self._check_unchanged(workspace, inputs)
            found |= {"boundary": observed["boundary"], "settings": settings_digest(observed)}
            run = self._write(run, "RUNNING", "worker_verified", found)
            ended = ask(self.backend.run, step)
            if refused:
                raise refused[0]
            step()
            found["usage"] = _usage(ended.usage)
            self._check_usage(wanted["limits"], found["usage"])
            if type(ended.code) is not int or ended.code != 0:
                raise ContractError("nonzero_exit")
            outputs = self._collect(workspace, wanted)
            self._check_unchanged(workspace, inputs)
            state, reason = "SUCCEEDED", "output_accepted"
        except ContractError as error:
            reason = error.code
            running = run["payload"]["state"] == "RUNNING"
            state = _ENDED_AS.get(reason, "FAILED" if running else "REFUSED")
        except Exception:  # a backend may fail in any way, and none of them is a success
            state, reason = "FAILED", "backend_failed"
        finally:
            # Also reached when the process is being interrupted, which then continues.
            clean, residue = self._destroy(workspace)
            if not clean:
                state, reason = "FAILED", "teardown_failed"
            run = self._write(run, state, reason, {
                **found, "teardown": "CLEAN" if clean else "UNCLEAN", "residue": residue,
                "outputs": self._listed(wanted, outputs) if state == "SUCCEEDED" else [],
            })
            # Not after a failed teardown: something may still run, so nobody may take over yet.
            if clean:
                self._settle(run)
        return Outcome(run, outputs if state == "SUCCEEDED" else {})

    def recover(self) -> list[str]:
        """After a crash or a failed teardown: destroy what is left, then close open runs.

        Raises, and keeps the runner blocked, if something still cannot be removed.
        """
        self.store.refuse_nested()
        with self.workspaces.exclusive():
            if self._home() != self.home:
                raise ContractError("directory_changed")
            return self._recover()

    def _recover(self) -> list[str]:
        open_runs = self._open_runs()
        # Also ask about runs whose directory is gone: the worker itself may still be there.
        paths = {self.workspaces.directory / _directory(run) for run in open_runs}
        residue: dict[str, Any] = {}
        for path in sorted(paths.union(self.workspaces.leftovers())):
            clean, residue[path.name] = self._destroy(path)
            if not clean:
                raise ContractError("teardown_failed")
        closed = []
        for run in open_runs:
            pending = run["payload"]["state"] in ("STARTING", "RUNNING")
            self._write(
                run, "INTERRUPTED" if pending else run["payload"]["state"],
                "interrupted" if pending else "recovered",
                {"teardown": "CLEAN", "residue": residue[_directory(run)]},
            )
            closed.append(run["envelope"]["subject"]["id"])
        # Also those that were closed just before a crash.
        for run in self._unfinished():
            self._settle(run)
        # The first record is written before a worker starts. Without one, nothing ever ran. A runner that is
        # between the two now has another directory, and will be refused for that.
        for decision in self.broker.unfinished("run_worker"):
            if self.records.head(RUN, _subject(decision)) is None:
                self._never_began(decision)
        return closed

    def _never_began(self, decision: str) -> None:
        self.broker.settle(decision, outcome="interrupted", used=None, now=self.clock())

    # Checks

    def check_image(self, statement: Any, now: str) -> dict[str, Any]:
        """The image that ``statement`` allows now. Starts nothing."""
        signer = self.broker.authority.verify(statement, kind=IMAGE, role="image_signer", now=now)
        if signer.plane != "governance":
            raise ContractError("issuer_outside_governance")
        if statement["record"]["envelope"]["decision"]["outcome"] in ("DENY", "FAIL", "NO_DECISION"):
            raise ContractError("image_negative")
        image: dict[str, Any] = statement["record"]["payload"]
        self._not_revoked(statement, image)
        if now >= image["expires_at"]:
            raise ContractError("image_expired")
        if statement["record"]["envelope"]["policy_epoch"] != self.store.epoch:
            raise ContractError("stale_policy_epoch")
        return image

    def _not_revoked(self, statement: Any, image: dict[str, Any]) -> None:
        for item in (image["digest"], statement["record"]["envelope"]["digest"]):
            if self.store.is_revoked(item):
                raise ContractError("revoked")

    @staticmethod
    def _check_inputs(job: dict[str, Any], inputs: Mapping[str, bytes]) -> None:
        listed = {item["name"]: (item["digest"], item["size"]) for item in job["inputs"]}
        if any(type(data) is not bytes for data in inputs.values()) or listed != {
            name: (sha256(data), len(data)) for name, data in inputs.items()
        }:
            raise ContractError("input_mismatch")

    @staticmethod
    def _within(job: dict[str, Any], grant: Grant, now: str) -> None:
        limits = job["limits"]
        if grant.lease["worker_profile"] != job["profile"]:
            raise ContractError("worker_profile_mismatch")
        if any(limits[unit] > grant.ceiling[unit] for unit in ("cpu_seconds", "output_bytes")):
            raise ContractError("exceeds_grant")
        per_run = grant.lease.get("per_run", {})
        if any(limits[name] > value for name, value in per_run.items()):
            raise ContractError("exceeds_grant", "per_run")
        end = parse_time(now) + timedelta(seconds=limits["wall_seconds"])
        if end > parse_time(grant.lease["expires_at"]):
            raise ContractError("exceeds_grant", "wall_seconds")

    def _step(self, grant: Grant) -> None:
        self.broker.alive(grant.decision, self.clock())

    def _new_instance(self, started: Any) -> str:
        """One worker does one job. An identity seen before means that a worker was used again."""
        if not isinstance(started, Started) or not isinstance(started.instance, str) or (
            not _INSTANCE.match(started.instance)
        ):
            raise ContractError("worker_unidentified")
        if self.records.find(RUN, "worker", started.instance):
            raise ContractError("worker_reused")
        return started.instance

    def _settle(self, run: Record) -> None:
        """Tell the broker that this run is over. If that fails, its paths stay closed until the lease ends."""
        payload = run["payload"]
        usage = payload["usage"]
        with contextlib.suppress(ContractError):
            if self.broker.unsettled(payload["decision"]):
                self.broker.settle(
                    payload["decision"], outcome=_SETTLED_AS.get(payload["state"], "failed"),
                    used=None if usage is None else {
                        "actions": 1, "cpu_seconds": usage["cpu_seconds"], "tokens": 0,
                        "output_bytes": sum(item["size"] for item in payload["outputs"]), "cost_microunits": 0,
                    },
                    now=self.clock(),
                )
        if not self.broker.unsettled(payload["decision"]):
            with self.store.transaction():
                self.store.db.execute(
                    "DELETE FROM worker_unfinished WHERE run = ?", (run["envelope"]["subject"]["id"],)
                )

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
        outputs = {}
        with _folder(workspace, "output") as folder:
            with os.scandir(folder) as listing:
                for entry in listing:
                    entries.append(entry.name)
                    if len(entries) > len(declared) or entry.name not in declared:
                        raise ContractError("unexpected_output")
            if set(entries) != set(declared):
                raise ContractError("missing_output")
            for name in sorted(entries):
                data = _read_plain(folder, name, declared[name]["max_bytes"])
                kind = declared[name]["kind"]
                if kind is not None and load(data)["envelope"]["kind"] != kind:
                    raise ContractError("unexpected_output", "kind")
                outputs[name] = data
        return outputs

    @staticmethod
    def _check_unchanged(workspace: Path, inputs: Mapping[str, bytes]) -> None:
        with _folder(workspace, "input") as folder:
            if sorted(os.listdir(folder)) != sorted(inputs) or any(
                _read_plain(folder, name, len(data)) != data for name, data in inputs.items()
            ):
                raise ContractError("source_modified")

    def _destroy(self, workspace: Path) -> tuple[bool, dict[str, int] | None]:
        """Whether nothing is left, and the backend's count if it gave a usable one."""
        residue = None
        try:
            left = self.backend.destroy(workspace)
            if not isinstance(left, Destroyed):
                return False, None
            counts = {name: getattr(left, name) for name in _RESIDUE}
            if any(type(value) is not int or not 0 <= value <= _LARGEST for value in counts.values()):
                return False, None
            residue = counts
            # While something may still run, deleting under it proves nothing.
            if any(counts.values()):
                return False, residue
            self.workspaces.remove(workspace)
            return not os.path.lexists(workspace), residue
        except Exception:  # any doubt about teardown must block the runner
            return False, residue

    # Records

    def _home(self) -> str | None:
        row = self.store.db.execute("SELECT directory FROM worker_home").fetchone()
        return str(row[0]) if row else None

    def _unfinished(self) -> list[Record]:
        """Runs that are not clean or not settled. The table only says where to look; the records decide."""
        rows = self.store.db.execute("SELECT run FROM worker_unfinished ORDER BY rowid").fetchall()
        found = [self.records.head(RUN, str(row[0])) for row in rows]
        return [run for run in found if run is not None]

    def _open_runs(self) -> list[Record]:
        return [run for run in self._unfinished() if run["payload"]["teardown"] != "CLEAN"]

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
            "schema_version": "1.1.0", "worker": None, "boundary": None, "settings": None, "usage": None,
            "outputs": [], "teardown": "PENDING", "residue": None,
        }
        # One decision allows one run, so its digest names the run.
        subject = previous["envelope"]["subject"]["id"] if previous else _subject(changes["decision"])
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
        with self.store.transaction():
            self.records.append(record)
            self.store.db.execute("INSERT OR IGNORE INTO worker_unfinished VALUES (?)", (subject,))
        return record


def _subject(decision: str) -> str:
    return "worker:run:" + decision.removeprefix("sha256:")


def _directory(run: Record) -> str:
    return str(run["envelope"]["subject"]["id"].rsplit(":", 1)[1])


def _usage(reported: Any) -> dict[str, int]:
    """Exact whole numbers that a record can hold. Rounding down would hide an overrun."""
    usage = {name: reported[name] for name in _USAGE}
    if any(type(value) is not int or not 0 <= value <= _LARGEST for value in usage.values()):
        raise ContractError("backend_failed")
    return usage


@contextmanager
def _folder(workspace: Path, name: str) -> Iterator[int]:
    """Open one of our directories. The command may have put a link in its place."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        outer = os.open(workspace, flags)
        try:
            folder = os.open(name, flags, dir_fd=outer)
        finally:
            os.close(outer)
    except OSError:
        raise ContractError("unexpected_output", "not a directory") from None
    try:
        yield folder
    finally:
        os.close(folder)


def _read_plain(folder: int, name: str, limit: int) -> bytes:
    """Read a regular, unshared file of at most ``limit`` bytes. Never follows a link."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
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
