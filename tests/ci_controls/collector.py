"""Connects the CI collector of #26 to the control cases. It forwards calls and adds no check.

Run it as described in docs/verification/ci/results.md. The synthetic GitHub below is written for these cases and shares
nothing with the collector's own tests.
"""

import sys
from base64 import b64encode
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ci_collector import Journal, Patch, PolicySnapshot, Response, collect, decide, fetch, journal, scope  # type: ignore[import-not-found]
from fzkml_common import ContractError, Ledger, canonical, ledger, load, sha256

from .interface import Refused, Subject, Transport
from .matrix import matrix

ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    sys.path.append(ROOT)  # adapters/ sits next to src/, not in it.

from adapters.core import refuse_secrets  # type: ignore[import-not-found]  # isort: skip

BEFORE, START, END, AFTER = (f"2030-01-02T0{hour}:00:00Z" for hour in (1, 2, 3, 4))
BLOB, TREE = "5" * 40, "6" * 40


class AcceptsAnything:
    """Takes acceptance out of the picture, so that only the collector's own checks can refuse."""

    def accepts(self, record: Any) -> bool:
        return True


class Hub:
    """Answers like GitHub about one run. ``last`` replaces fields of the newest attempt.

    ``stated`` is the repository that the answers name, if not the one that was asked.
    """

    def __init__(
        self, name: str, run: int, commit: str, path: str, job: str, attempts: int = 1,
        artifact: str | None = None, pull: Mapping[str, str] | None = None, last: Mapping[str, Any] | None = None,
        stated: str | None = None, artifact_commit: str | None = None,
    ) -> None:
        base, runs = f"repos/{name}", f"repos/{name}/actions/runs/{run}"
        about_repository = {"id": 1, "full_name": stated or name}
        self.answers: dict[str, Any] = {
            base: about_repository,
            f"{base}/contents/.github/workflows/{path}": {"sha": BLOB},
            f"{base}/contents/rust-toolchain.toml": {"content": b64encode(b'channel = "1.85.1"\n').decode()},
            f"{runs}/artifacts": self.page("artifacts", [] if artifact is None else [{
                "id": 1, "name": "out", "digest": artifact, "size_in_bytes": 1, "expired": False, "expires_at": AFTER,
                "workflow_run": {"id": run, "head_sha": artifact_commit or commit, "run_attempt": attempts},
            }]),
        }
        checks = []
        for number in range(1, attempts + 1):
            about = {
                "id": run, "repository": about_repository, "run_attempt": number, "workflow_id": 11,
                "path": f".github/workflows/{path}",
                "event": "pull_request" if pull else "push", "status": "completed", "conclusion": "success",
                "head_sha": commit, "head_commit": {"tree_id": TREE}, "run_started_at": START, "updated_at": END,
                "actor": {"id": 5, "type": "User"}, "referenced_workflows": [],
                "pull_requests": [{"number": 7, "base": {"sha": pull["base"]}, "head": {"sha": pull["head"]}}] if pull else [],
            }
            self.answers[runs] = dict(about)
            if number == attempts:
                about.update(last or {})
            self.answers[f"{runs}/attempts/{number}"] = about
            rows = {"id": number, "name": job, "status": "completed", "conclusion": "success", "head_sha": commit}
            own = {"run_id": run, "run_attempt": about["run_attempt"], "labels": ["ubuntu-24.04"], "steps": []}
            self.answers[f"{runs}/attempts/{number}/jobs"] = self.page(
                "jobs", [{**rows, **own}])
            checks.append({**rows, "app": {"id": 1}})
        self.answers[f"{base}/commits/{commit}/check-runs"] = self.page("check_runs", checks)

    @staticmethod
    def page(field: str, items: list[Any]) -> dict[str, Any]:
        return {"total_count": len(items), field: items}

    def get(self, path: str, params: Mapping[str, str]) -> Any:
        found = self.answers.get(path)
        return Response(404 if found is None else 200, found)


def _collect(hub: Hub, name: str, run: int, job: str) -> list[Any]:
    snapshots = [
        PolicySnapshot(moment, source, ((job, 1),) if source == "rulesets" else ())
        for moment in (BEFORE, AFTER) for source in ("branch_protection", "rulesets")
    ]
    return list(collect(hub, name, run, observed_at=AFTER, snapshots=snapshots, refuse=refuse_secrets))


def _qualify(
    receipt: Any, name: str, path: str, job: str, head: str, base: str | None = None,
    artifacts: Mapping[str, str] | None = None, patches: tuple[Any, Any] = (None, None),
) -> None:
    contract = {
        "repository": name, "revision": head, "workflow": {"path": f".github/workflows/{path}", "blob": BLOB},
        "called": [], "jobs": [{
            "name": job, "caller": None, "lane": None, "runs_on": ["push", "pull_request"], "may_run_on": []}],
    }
    decision = decide(
        receipt, created_at=AFTER, contract=contract, current_head=head, current_base=base,
        expected_artifacts=artifacts, tested_patch=patches[0], current_patch=patches[1],
        # The scope is taken from the run itself: these cases do not vary it.
        expected_scope=scope(receipt["payload"]), acceptance=AcceptsAnything(),
    )
    if decision["envelope"]["decision"]["outcome"] != "PASS":
        raise Refused


class Collector(Subject):
    name = "ci_collector"
    sources = (Path(journal.__file__), Path(ledger.__file__))

    # Not offered: admit, expand, persist, finish, identify, match. It fetches metadata only, never an
    # artifact or a log, and does not run inside a source job.

    def fetch(self, transport: Transport, url: str, token: str, limit: int) -> bytes:
        """Every HTTPS origin in the case is a permitted destination, so only the redirect rules can refuse."""
        origins = {f"https://{urlsplit(item).netloc}" for item in transport.routes if item.startswith("https:")}
        try:
            data: bytes = fetch(transport, url, limit=limit, destinations=origins, token=token).body
        except ContractError:
            raise Refused from None
        return data

    def collect(self, folder: Path, items: list[tuple[str, bytes]]) -> None:
        """Each item is one run. Its number is the run id and its content the job name."""
        store = Ledger(folder / "journal.db")
        try:
            for name, data in items:
                run, job = int(name.removeprefix("item-")) + 1, data.decode()
                Journal(store).record(_collect(Hub("example/synthetic", run, "a" * 40, "checks.yml", job), "example/synthetic", run, job))
        finally:
            store.close()

    def collected(self, folder: Path) -> list[tuple[str, bytes]]:
        store = Ledger(folder / "journal.db")
        try:
            return [
                (f"item-{record['payload']['run']['id'] - 1}", record["payload"]["jobs"][0]["name"].encode())
                for record in store.history("ci_receipt.receipt")
            ]
        finally:
            store.close()

    def receipt(self) -> bytes:
        return canonical(_collect(Hub("example/synthetic", 1, "a" * 40, "checks.yml", "unit"), "example/synthetic", 1, "unit")[0])

    def parse(self, data: bytes) -> Any:
        try:
            return load(data)
        except ContractError:
            raise Refused from None

    def attribute(self, expected: Mapping[str, Any], reported: Mapping[str, Any]) -> None:
        """``expected`` is what the caller asks about. ``reported`` is what GitHub answers."""
        wanted, name = (item["repository"].removeprefix("github.com/") for item in (expected, reported))
        hub = Hub(
            wanted, expected["run_id"], reported["commit"], reported["workflow"], reported["job"], expected["attempt"],
            reported["artifact"], last={"id": reported["run_id"], "run_attempt": reported["attempt"]},
            stated=name, artifact_commit=reported["artifact_commit"],
        )
        try:
            receipts = _collect(hub, wanted, expected["run_id"], reported["job"])
            _qualify(receipts[-1], wanted, expected["workflow"], expected["job"], expected["commit"],
                     artifacts={"out": expected["artifact"]})
        except ContractError:
            raise Refused from None

    def bind(self, reviewed: Mapping[str, str], current: Mapping[str, str]) -> None:
        """The run tested ``reviewed``. ``current`` is the pull request now."""
        name = "example/synthetic"
        tested, now = (Patch(name, item["base"], item["head"], item["patch"]) for item in (reviewed, current))
        try:
            receipts = _collect(Hub(
                "example/synthetic", 1, reviewed["head"], "checks.yml", "unit", pull=reviewed), "example/synthetic", 1, "unit")
            _qualify(receipts[-1], "example/synthetic", "checks.yml", "unit", current["head"], current["base"], patches=(tested, now))
        except ContractError:
            raise Refused from None


def main(repository: str, commit: str, created_at: str) -> None:
    adapter = sha256(Path(__file__).read_bytes()).removeprefix("sha256:")
    source = {"repository": repository, "commit": commit, "adapter": f"ci_controls.collector:{adapter}"}
    record = matrix(Collector(), created_at=created_at, source=source)
    sys.stdout.buffer.write(canonical(record) + b"\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
