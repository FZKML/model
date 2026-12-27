"""Parse one identified source under a capability and live rights, or quarantine it."""

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, load, reference, seal, sha256, verify
from policy import RightsEngine
from trust_boundary import Gate
from worker import Runner

from .limits import CEILINGS, Meter
from .output import ARCHIVES, check_document, hidden_characters
from .parsers import IMPLEMENTATION, PARSERS, decode

RUN = "parser.run"
REQUEST = "parser.request"
DOCUMENT = "parser.document"
# Trying again can only help when the machine, not the input, was the reason.
_RETRY = ("time_exceeded",)
# Endings of a worker that say nothing about the document. Any other ending counts against it.
_MACHINE_STATES = ("REFUSED", "CANCELLED", "TIMED_OUT", "INTERRUPTED")
_MACHINE_REASONS = ("backend_failed", "teardown_failed")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS parser_quarantine (
  source_digest TEXT NOT NULL, implementation TEXT NOT NULL, PRIMARY KEY (source_digest, implementation)
) STRICT;
CREATE TRIGGER IF NOT EXISTS parser_quarantine_no_update BEFORE UPDATE ON parser_quarantine
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS parser_quarantine_no_delete BEFORE DELETE ON parser_quarantine
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""


@dataclass(frozen=True)
class Outcome:
    run: Record
    document: Record | None
    """None whenever the run is quarantined, so there is nothing an index could store."""


@dataclass(frozen=True)
class Placement:
    """Where to parse outside this process: a runner, its signed image, and the broker's decision."""

    runner: Runner
    image: Any
    decision: Record


class _NotRun(Exception):
    """The worker was refused before it got the document, so nothing was learned about it."""


def _check_request(request: Record) -> dict[str, Any]:
    verify(request)
    if request["envelope"]["kind"] != REQUEST:
        raise ContractError("wrong_record_kind")
    wanted: dict[str, Any] = request["payload"]
    pinned = PARSERS.get((wanted["parser"]["name"], wanted["parser"]["version"]))
    if pinned is None:
        raise ContractError("parser_not_pinned")
    if wanted["format"] not in pinned[0]:
        raise ContractError("unsupported_format")
    if any(value > CEILINGS[name] for name, value in wanted["limits"].items()):
        raise ContractError("limit_too_high")
    if wanted["source"]["size"] > wanted["limits"]["input_bytes"]:
        raise ContractError("input_too_large")
    return wanted


def _key(wanted: dict[str, Any]) -> str:
    """Same source, parser code and limits: same run."""
    return hashlib.sha256(canonical({**wanted, "implementation": IMPLEMENTATION})).hexdigest()


class Parsing:
    def __init__(
        self, engine: RightsEngine, gate: Gate, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        self.engine = engine
        self.gate = gate
        self.records = engine.store.records
        self.monotonic = monotonic
        engine.store.db.executescript(_SCHEMA)

    @staticmethod
    def resource(request: Record) -> dict[str, str]:
        """What the ``parse`` capability must name: this source and this exact request."""
        return {"id": request["payload"]["source"]["identity"], "digest": request["envelope"]["digest"]}

    def parse(
        self, request: Record, data: bytes, *, crossing: tuple[Any, Any], rights: Record, now: str,
        worker: Placement | None = None,
    ) -> Outcome:
        """Raise if the parse is not permitted. Quarantine it if the input or output is unsafe.

        With ``worker``, no parser runs in this process. The runner accepts only a mock today, so
        that changes nothing about which sources are allowed.
        """
        wanted = _check_request(request)
        source = self.engine.registry.require(wanted["source"]["identity"])
        if (len(data), sha256(data)) != (wanted["source"]["size"], wanted["source"]["digest"]) or (
            source["payload"]["artifact"]
            != {"digest": wanted["source"]["digest"], "size": wanted["source"]["size"]}
        ):
            raise ContractError("input_mismatch")
        if source["payload"]["ecosystem"] != "synthetic":
            raise ContractError("isolation_required")
        job = worker_job(request, _image_digest(worker.image)) if worker else None
        subject = f"parser:run:{_key(wanted)}"
        previous = self.records.head(RUN, subject)
        # By content, so that another name, format or limit does not get around it.
        held = (wanted["source"]["digest"], IMPLEMENTATION)
        if self.engine.store.db.execute(
            "SELECT 1 FROM parser_quarantine WHERE source_digest = ? AND implementation = ?", held
        ).fetchone():
            raise ContractError("quarantined")
        asked, capability = crossing
        try:
            action = asked["record"]["payload"]["action"]
            resource = asked["record"]["payload"]["resource"]
            holder = asked["record"]["envelope"]["actor"]["id"]
        except (KeyError, TypeError):
            raise ContractError("schema_violation") from None
        if action != "parse":
            raise ContractError("action_mismatch")
        if resource != self.resource(request):
            raise ContractError("resource_mismatch")
        use = {
            "principal": holder, "operation": "indexing", "identity": wanted["source"]["identity"], "now": now,
        }
        with self.engine.using(rights, **use):
            pass
        crossed = self.gate.check(asked, capability, now=now)
        if not crossed.allowed:
            raise ContractError(crossed.reason)
        payload: dict[str, Any] | None = None
        placed: Record | None = None
        retry = False
        try:
            if worker is None or job is None:
                payload = self._execute(wanted, data)
            else:
                placed, output = self._in_worker(worker, job, request, data)
                if output is None:
                    ended = placed["payload"]
                    retry = ended["state"] in _MACHINE_STATES or ended["reason"] in _MACHINE_REASONS
                    raise ContractError(ended["reason"])
                # Only the payload counts. The worker's own envelope says nothing we rely on.
                payload = load(output)["payload"]
            check_document(payload, wanted, data, IMPLEMENTATION)
            document = self._seal_document(payload, request, now)
            reason = "output_verified"
            if previous and previous["payload"]["output"] and (
                previous["payload"]["output"]["digest"] != document["envelope"]["subject"]["digest"]
            ):
                raise ContractError("not_reproducible")
        except ContractError as error:
            document, reason = None, "output_too_large" if error.code == "too_large" else error.code
        except _NotRun as error:
            raise error.args[0] from None
        except Exception:  # hostile input may break a parser in any way; none of them is a result
            document, reason = None, "parser_failed"
        if document is None and not retry and reason not in _RETRY:
            with self.engine.store.transaction():
                self.engine.store.db.execute("INSERT OR IGNORE INTO parser_quarantine VALUES (?, ?)", held)
        if worker is not None:
            now = use["now"] = max(now, worker.runner.clock())
        # Rights may have been withdrawn while the parser ran.
        with self.engine.using(rights, **use):
            run = self._record(subject, request, wanted, document, reason, rights, capability, now, placed)
        return Outcome(run, document)

    @staticmethod
    def _in_worker(worker: Placement, job: Record, request: Record, data: bytes) -> tuple[Record, bytes | None]:
        """The record of the worker run, and its output file unless the run was refused."""
        inputs = {"request.json": canonical(request), "source": data}
        try:
            outcome = worker.runner.run(job, worker.image, inputs, worker.decision)
        except ContractError as error:
            raise _NotRun(error) from None
        return outcome.record, outcome.outputs.get("document.json")

    def _execute(self, wanted: dict[str, Any], data: bytes) -> dict[str, Any]:
        _, parse = PARSERS[wanted["parser"]["name"], wanted["parser"]["version"]]
        parts = parse(data, wanted["limits"], Meter(wanted["limits"]["seconds"], self.monotonic))
        return {
            "schema_version": "1.0.0", "source": wanted["source"], "format": wanted["format"],
            "parser": {**wanted["parser"], "implementation": IMPLEMENTATION}, **parts,
            "hidden_characters": 0 if parts["members"] else hidden_characters(decode(data)),
            "trusted": False,
        }

    @staticmethod
    def _seal_document(payload: dict[str, Any], request: Record, now: str) -> Record:
        envelope = request["envelope"]
        return seal(
            kind=DOCUMENT, subject_id=f"parser:document:{_key(request['payload'])}", payload=payload,
            purpose="indexing", actor={"id": "worker:parser", "role": "parser"},
            policy_epoch=envelope["policy_epoch"], created_at=now, inputs=[reference("request", request)],
            reasons=["parsed"], invalidated_by=["parser_changed", "rights_withdrawn", "source_changed"],
        )

    def _record(
        self, subject: str, request: Record, wanted: dict[str, Any], document: Record | None, reason: str,
        rights: Record, capability: Any, now: str, placed: Record | None = None,
    ) -> Record:
        previous = self.records.head(RUN, subject)
        run = seal(
            kind=RUN, subject_id=subject,
            payload={
                "schema_version": "1.1.0" if placed else "1.0.0", "request": request["envelope"]["digest"],
                "source": wanted["source"], "format": wanted["format"],
                "parser": {**wanted["parser"], "implementation": IMPLEMENTATION},
                "limits": wanted["limits"], "isolation": "worker" if placed else "in_process_synthetic",
                "rights": rights["envelope"]["digest"],
                "capability": capability["record"]["envelope"]["digest"],
                "status": "ACCEPTED" if document else "QUARANTINED", "reason": reason,
                "output": {
                    "schema": "parser/document-1.0.0.json",
                    "digest": document["envelope"]["subject"]["digest"],
                } if document else None,
                "attempt": previous["payload"]["attempt"] + 1 if previous else 1,
                **({"worker": {
                    "run": placed["envelope"]["digest"], "state": placed["payload"]["state"],
                    "boundary": placed["payload"]["boundary"],
                }} if placed else {}),
            },
            purpose="indexing", actor={"id": "worker:parser", "role": "parser"},
            policy_epoch=self.records.epoch, created_at=now,
            inputs=[reference("request", request), reference("rights", rights)],
            outcome="PASS" if document else "FAIL", reasons=[reason],
            invalidated_by=["parser_changed", "rights_withdrawn", "source_changed"], previous=previous,
        )
        self.records.append(run)
        return run


def _image_digest(image: Any) -> str:
    """Only to name the image in the job. The runner checks who signed it."""
    try:
        return str(image["record"]["payload"]["digest"])
    except (KeyError, TypeError):
        raise ContractError("schema_violation") from None


def worker_job(request: Record, image: str) -> Record:
    """The same parse as a job for the ``document_parsing`` worker of #21.

    Its document must go through ``check_document`` like any other. Archives are refused, because
    nothing outside the worker could tell a true listing from a false one.
    """
    wanted = _check_request(request)
    if wanted["format"] in ARCHIVES:
        raise ContractError("listing_not_verifiable")
    record = canonical(request)
    return seal(
        kind="worker.job", subject_id=f"parser:job:{_key(wanted)}",
        payload={
            "schema_version": "1.0.0", "profile": "document_parsing", "command": "parse", "image": image,
            "inputs": [
                {"name": "request.json", "digest": sha256(record), "size": len(record)},
                {"name": "source", "digest": wanted["source"]["digest"], "size": wanted["source"]["size"]},
            ],
            "outputs": [{"name": "document.json", "kind": DOCUMENT, "max_bytes": 1 << 20}],
            "limits": {
                "cpu_millis": 1000, "cpu_seconds": 2 * wanted["limits"]["seconds"], "memory_bytes": 512 << 20,
                "open_files": 64, "output_bytes": 1 << 20, "output_files": 1, "pids": 4,
                "scratch_bytes": 1 << 20, "wall_seconds": 4 * wanted["limits"]["seconds"],
            },
        },
        purpose="indexing", actor=request["envelope"]["actor"],
        policy_epoch=request["envelope"]["policy_epoch"], created_at=request["envelope"]["created_at"],
        inputs=[reference("request", request)],
    )
