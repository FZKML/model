"""A synthetic GitHub, and receipts collected from it (#26). No product data, no network."""

from base64 import b64encode
from collections.abc import Mapping
from typing import Any

from ci_collector import Patch, PolicySnapshot, Response, collect, decide, scope
from fzkml_common import Record
from support import digest, encode

from .ci_event import CI, COMMIT, CPU, TREE, core

NAMES = {"core": "FZKML/fzkml", "os": "FZKML/fzkml-os"}
APP = 15368
BEFORE, START, END, AFTER = (f"2030-01-02T0{hour}:00:00Z" for hour in (1, 2, 3, 4))


def policy(*contexts: str, times: tuple[str, ...] = (BEFORE, AFTER), app: int = APP) -> list[PolicySnapshot]:
    return [
        PolicySnapshot(time, source, tuple((name, app) for name in contexts) if source == "branch_protection" else ())
        for time in times for source in ("branch_protection", "rulesets")
    ]


class World:
    """Answers GET requests from plain data. Tests change the data to break things."""

    def __init__(self, contract: dict[str, Any], event: str = "push") -> None:
        self.contract, self.event = contract, event
        self.repository = contract["repository"]
        self.base = f"repos/{self.repository}"
        self.page_limit = 100
        self.missing: set[str] = set()  # "<path>" or "<path>?<page>"
        self.requests: list[str] = []
        self.artifacts: list[dict[str, Any]] = []
        self.attempts: list[dict[str, Any]] = []
        self.other_checks: list[dict[str, Any]] = []
        self.pull_requests = [{"number": 7, "base": {"sha": "d" * 40}, "head": {"sha": COMMIT}}] \
            if event == "pull_request" else []
        self.attempt()

    def attempt(self, conclusion: str | None = "success", **conclusions: str | None) -> None:
        """Add an attempt. A conclusion of None removes the job."""
        number = len(self.attempts) + 1
        rows = []
        for index, job in enumerate(self.contract["jobs"]):
            usual = "skipped" if core.expectation(job, self.event) == "SKIPS" else "success"
            result = conclusions.get(job["name"], usual)
            if result is not None:
                rows.append(self.job(number * 1000 + index, job["name"], result, number))
        self.attempts.append({"conclusion": conclusion, "jobs": rows})

    @staticmethod
    def job(id: int, name: str, conclusion: str, attempt: int) -> dict[str, Any]:
        return {
            "id": id, "name": name, "status": "completed", "conclusion": conclusion,
            "labels": ["ubuntu-24.04"], "head_sha": COMMIT, "run_attempt": attempt, "run_id": 101,
            "steps": [{"number": 1, "name": "Synthetic step", "status": "completed",
                       "conclusion": conclusion}],
        }

    def check(self, id: int, name: str, conclusion: str | None, app: int = APP, head: str = COMMIT) -> dict[str, Any]:
        return {"id": id, "name": name, "app": {"id": app}, "head_sha": head, "status": "completed",
                "conclusion": conclusion}

    def run(self, number: int) -> dict[str, Any]:
        return {
            "id": 101, "repository": {"id": 1, "full_name": self.repository}, "run_attempt": number, "workflow_id": 11, "path": self.contract["workflow"]["path"],
            "event": self.event, "status": "completed", "conclusion": self.attempts[number - 1]["conclusion"],
            "head_sha": COMMIT, "head_commit": {"tree_id": TREE}, "run_started_at": START, "updated_at": END,
            "actor": {"id": 5, "type": "User", "login": "synthetic-person"},
            "pull_requests": self.pull_requests,
            "referenced_workflows": [
                {"path": f"{self.repository}/{item['path']}@refs/heads/main", "sha": COMMIT}
                for item in self.contract["called"]
            ],
        }

    def lists(self) -> dict[str, tuple[str, list[dict[str, Any]]]]:
        found = {
            f"{self.base}/actions/runs/101/attempts/{number}/jobs": ("jobs", item["jobs"])
            for number, item in enumerate(self.attempts, 1)
        }
        own = [self.check(job["id"], job["name"], job["conclusion"])
               for item in self.attempts for job in item["jobs"]]
        found[f"{self.base}/commits/{COMMIT}/check-runs"] = ("check_runs", own + self.other_checks)
        found[f"{self.base}/actions/runs/101/artifacts"] = ("artifacts", [
            {"workflow_run": {"id": 101, "head_sha": COMMIT}, **item} for item in self.artifacts])
        return found

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        self.requests.append(path)
        if path in self.missing or f"{path}?{params.get('page')}" in self.missing:
            return Response(502, None)
        if path in (lists := self.lists()):
            field, items = lists[path]
            size, page = min(int(params["per_page"]), self.page_limit), int(params["page"])
            return Response(200, {"total_count": len(items), field: items[(page - 1) * size:page * size]})
        blobs = {item["path"]: item["blob"] for item in (self.contract["workflow"], *self.contract["called"])}
        plain: dict[str, Any] = {
            self.base: {"id": 1, "full_name": self.repository},
            f"{self.base}/actions/runs/101": self.run(len(self.attempts)),
            f"{self.base}/contents/rust-toolchain.toml": {
                "content": b64encode(b'[toolchain]\nchannel = "1.85.1"\n').decode()},
            **{f"{self.base}/contents/{name}": {"sha": blob} for name, blob in blobs.items()},
            **{f"{self.base}/actions/runs/101/attempts/{n}": self.run(n)
               for n in range(1, len(self.attempts) + 1)},
        }
        return Response(200, plain[path]) if path in plain else Response(404, None)

    def collect(self, snapshots: list[PolicySnapshot] | None = None) -> list[Record]:
        required = "ci-summary" if self.contract is CI else "required-cpu"
        return collect(self, self.repository, 101, observed_at=AFTER, refuse=core.refuse_secrets,
                       snapshots=policy(required) if snapshots is None else snapshots)

    def decide(self, receipt: Record, **options: Any) -> Record:
        settings: dict[str, Any] = {"created_at": AFTER, "contract": self.contract, "current_head": COMMIT,
                                    "current_base": "d" * 40, "expected_scope": scope(receipt["payload"])}
        if self.event == "pull_request":
            same = Patch(self.repository, "d" * 40, COMMIT, digest("9"))
            now = same._replace(base=options.get("current_base") or same.base,
                                head=options.get("current_head") or same.head)
            settings.update(tested_patch=same, current_patch=now)
        return decide(receipt, **{**settings, **options})


def build() -> dict[str, bytes]:
    retried = World(CPU)
    retried.attempts.clear()
    retried.attempt("failure", proof="failure", **{"required-cpu": "failure"})
    retried.attempt()
    first, second = retried.collect()
    hosted = World(CI)
    receipt = hosted.collect()[0]
    pull = World(CPU, "pull_request")
    return {
        "valid/core-failed-attempt.json": encode(first),
        "valid/core-green-retry.json": encode(second),
        "valid/core-failed-decision.json": encode(retried.decide(first)),
        "valid/core-retry-decision.json": encode(retried.decide(second)),
        "valid/os-optional-skip.json": encode(receipt),
        "valid/os-optional-skip-decision.json": encode(hosted.decide(receipt)),
        "valid/core-pull-request-decision.json": encode(pull.decide(pull.collect()[0])),
    }
