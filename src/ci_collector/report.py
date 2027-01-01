"""One report over many runs, from a recording that anybody can replay offline. See REPORT.md (#26).

  PYTHONPATH=src:. python3 -m ci_collector.report save FILE OWNER/REPO RUN_ID...
  PYTHONPATH=src:. python3 -m ci_collector.report replay FILE

``save`` sends GET requests for public metadata. ``replay`` sends nothing.
"""

import json
import os
import sys
from base64 import b64encode
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adapters import core
from adapters import os as os_adapter
from fzkml_common import ContractError, Record, reference, seal, sha256

from . import HttpsTransport, Response, Transport, collect, decide
from .collect import toolchain_channel

MAX_RECORDING = 64 << 20
_VERSION = "ci-recording-2"  # 1 had neither a run's repository nor a job's run_id.
# Fields that the collector reads. Nothing else is written down: names, addresses, commit messages, settings.
_KEPT = frozenset({
    "actor", "app", "artifacts", "base", "check_runs", "conclusion", "content", "digest", "event", "expired", "expires_at",
    "full_name", "head", "head_commit", "head_sha", "id", "jobs", "labels", "name", "number", "path", "pull_requests",
    "referenced_workflows", "repository", "run_attempt", "run_id", "run_started_at", "sha", "size_in_bytes", "status", "steps", "total_count", "tree_id",
    "repository_id", "type", "updated_at", "workflow_id", "workflow_run",
})
# These hold a person's or an app's name beside the id.
_NAMELESS = ("actor", "app", "head_commit")


def _reduce(value: Any, nameless: bool = False) -> Any:
    if isinstance(value, list):
        return [_reduce(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: _reduce(item, key in _NAMELESS) for key, item in value.items()
            if key in _KEPT and not (nameless and key == "name")}


def _line(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode() + b"\n"


class Recorder:
    """Passes answers on and remembers them in order. The collector sees exactly what is recorded."""

    def __init__(self, transport: Transport, repository: str, at: str, runs: Sequence[int]) -> None:
        self.transport = transport
        self.lines = [_line({"at": at, "recording": _VERSION, "repository": repository, "runs": list(runs)})]

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        answer = self.transport.get(path, params)
        body = _reduce(answer.body)
        if isinstance(body, dict) and "content" in body:
            content = body.pop("content")
            if path.endswith("/contents/rust-toolchain.toml"):
                channel = toolchain_channel(content)
                core.refuse_secrets(channel)
                text = f'channel = "{channel}"\n' if channel is not None else ""
                body["content"] = b64encode(text.encode()).decode()
        core.refuse_secrets(body)
        self.lines.append(_line({"body": body, "params": dict(params), "path": path, "status": answer.status}))
        return Response(answer.status, body)

    def data(self) -> bytes:
        return b"".join(self.lines)


class Replay:
    """Gives the recorded answers back, in the recorded order and to the same questions only."""

    def __init__(self, data: bytes) -> None:
        if len(data) > MAX_RECORDING:
            raise ContractError("too_large")
        try:
            about, *self._answers = [json.loads(line) for line in data.decode("utf-8").splitlines()]
            if about["recording"] != _VERSION or data != b"".join(map(_line, [about, *self._answers])):
                raise ContractError("malformed_recording")
            self.repository, self.at, self.runs = str(about["repository"]), str(about["at"]), [int(item) for item in about["runs"]]
        except ContractError:
            raise
        except (KeyError, RecursionError, TypeError, ValueError):
            raise ContractError("malformed_recording") from None
        self._answers.reverse()

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        # Another question means another collector, or a recording that was cut or joined.
        answer = self._answers.pop() if self._answers else None
        if answer is not None and (not isinstance(answer, dict) or set(answer) != {"body", "params", "path", "status"}
                                   or type(answer["status"]) is not int):
            raise ContractError("malformed_recording")
        if answer is None or (answer["path"], answer["params"]) != (path, dict(params)):
            raise ContractError("not_recorded")
        return Response(answer["status"], answer["body"])

    def finish(self) -> None:
        if self._answers:
            raise ContractError("not_recorded")


def report(transport: Transport, repository: str, runs: Iterable[int], *, at: str) -> Record:
    """Every attempt of every run, failures included. A run that cannot be collected is listed with its reason."""
    wanted = list(runs)
    if not wanted or len(set(wanted)) != len(wanted):
        raise ContractError("duplicate_run" if wanted else "no_runs")
    contracts = {path: item for adapter in (core, os_adapter) for path, item in adapter.CONTRACTS.items()
                 if item["repository"].lower() == repository.lower()}
    rows, inputs = [], []
    for run in wanted:
        row: dict[str, Any] = {"run": run, "refused": None, "attempts": []}
        rows.append(row)
        try:
            receipts = collect(transport, repository, run, observed_at=at, refuse=core.refuse_secrets)
        except ContractError as error:
            if error.code in ("malformed_recording", "not_recorded"):
                raise  # A faulty replay is not a fact about the run.
            row["refused"] = error.code
            continue
        for receipt in receipts:
            body = receipt["payload"]
            decision = decide(receipt, created_at=at, contract=contracts.get(body["workflow"]["path"]), other_contracts=contracts)
            row["attempts"].append({
                "attempt": body["run"]["attempt"], "event": body["run"]["event"], "commit": body["commit"],
                "conclusion": body["run"]["conclusion"], "collection": body["collection"]["state"],
                "problems": body["collection"]["problems"], "receipt": receipt["envelope"]["digest"],
                "outcome": decision["envelope"]["decision"]["outcome"], "reasons": decision["envelope"]["decision"]["reasons"],
            })
            inputs.append(reference("receipt", receipt))
    return seal(
        kind="ci_receipt.report", subject_id=f"report:{repository}",
        payload={"schema_version": "1.0.0", "repository": repository, "observed_at": at, "runs": rows},
        purpose="evidence", actor={"id": "tool:ci-collector", "role": "producer"}, policy_epoch=0, created_at=at, inputs=inputs,
        outcome="NO_DECISION", reasons=["metadata_only", *(["runs_refused"] if any(row["refused"] for row in rows) else [])],
        invalidated_by=["collector_changed", "newer_attempt"],
    )


def save(transport: Transport, repository: str, runs: Sequence[int], *, at: str) -> tuple[bytes, Record]:
    recorder = Recorder(transport, repository, at, runs)
    found = report(recorder, repository, runs, at=at)
    return recorder.data(), found


def replay(data: bytes) -> Record:
    source = Replay(data)
    found = report(source, source.repository, source.runs, at=source.at)
    source.finish()
    return found


def main(arguments: list[str]) -> int:
    if len(arguments) >= 4 and arguments[0] == "save":
        path = Path(arguments[1])
        # Never an argument: a report must not claim a time at which nobody looked.
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data, found = save(HttpsTransport(os.environ.get("GH_TOKEN")), arguments[2], [int(item) for item in arguments[3:]], at=now)
        with path.open("xb") as file:  # An earlier recording is never replaced.
            file.write(data)
    elif len(arguments) == 2 and arguments[0] == "replay":
        data = Path(arguments[1]).read_bytes()
        found = replay(data)
    else:
        print(__doc__)
        return 2
    for row in found["payload"]["runs"]:
        if row["refused"]:
            print(f"{row['run']}: refused, {row['refused']}")
        for item in row["attempts"]:
            print(f"{row['run']} attempt {item['attempt']}: {item['event']}, {item['conclusion']}, "
                  f"{item['collection']}, {item['outcome']}: {', '.join(item['reasons'])}")
    print(f"recording {sha256(data)}\nreport    {found['envelope']['digest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
