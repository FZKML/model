"""Collect every attempt of a run as its own receipt."""

import re
from base64 import b64decode
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple

from fzkml_common import ContractError, Record, parse_time, payload_digest, reference, seal

from .transport import API_VERSION, Transport, require_metadata

VERSION = "1.2.0"
PAGE = 100
MAX_PAGES = 100
_CONFIG = {"checks": "all", "logs": False, "max_pages": MAX_PAGES, "page_size": PAGE}
ARTIFACT_ATTEMPT_CONFIG = payload_digest({**_CONFIG, "artifact_scope": "attempt"})
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
_CHANNEL = re.compile(r'^channel\s*=\s*"([A-Za-z0-9._-]+)"', re.M)

# What this metadata cannot show, whatever the run did.
UNAVAILABLE = ("attestation", "lane_plan", "runner_image", "sbom", "test_results")


def artifact_attempt_unknown(receipt: Mapping[str, Any]) -> bool:
    """Include older receipts whose run-level artifact list lacks attempt attribution."""
    return "artifact_attempt" in receipt["unavailable"] or (
        receipt["run"]["latest_attempt"] > 1 and bool(receipt["artifacts"])
        and receipt["collector"]["config"] != ARTIFACT_ATTEMPT_CONFIG
    )


class PolicySnapshot(NamedTuple):
    """Required contexts as someone observed them at one moment."""

    observed_at: str
    source: str  # branch_protection or rulesets
    contexts: tuple[tuple[str, int | None], ...]


class _Pages:
    """Reads lists page by page and remembers why one is not whole."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.log: list[dict[str, Any]] = []
        self.incomplete: set[str] = set()
        self.contradictory: set[str] = set()

    def one(self, path: str, **params: str) -> Any:
        require_metadata(path)
        response = self.transport.get(path, params)
        return response.body if response.status == 200 else None

    def every(self, name: str, path: str, field: str, **params: str) -> list[dict[str, Any]]:
        require_metadata(path)
        items: list[dict[str, Any]] = []
        total = None
        for page in range(1, MAX_PAGES + 1):
            query = {**params, "per_page": str(PAGE), "page": str(page)}
            status, body = self.transport.get(path, query)
            if status != 200 or not isinstance(body, dict) or not isinstance(body.get(field), list):
                self.incomplete.add(f"{name}_page_missing")
                return items
            if total is not None and body["total_count"] != total:
                self.incomplete.add(f"{name}_changed_while_reading")
            total = body["total_count"]
            self.log.append(
                {"endpoint": name, "page": page, "items": len(body[field]), "total": total}
            )
            items += body[field]
            if len(items) >= total or not body[field]:
                break
        if len(items) < (total or 0):
            self.incomplete.add(f"{name}_page_missing")
        if len(items) > (total or 0):
            self.contradictory.add(f"{name}_count_differs")
        if len({item["id"] for item in items}) != len(items):
            self.contradictory.add(f"duplicate_{name}")
        return items


def _steps(job: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {key: step[key] for key in ("number", "name", "status", "conclusion")}
        for step in job.get("steps") or ()
    ]


def policy_at(snapshots: Iterable[PolicySnapshot], started_at: str, finished_at: str) -> dict[str, Any]:
    """The policy in force during a run, or UNKNOWN.

    Known only when snapshots from before the start and after the end agree.
    One taken today says nothing about an earlier run.
    """
    items = sorted(snapshots, key=lambda item: parse_time(item.observed_at))
    start, end = parse_time(started_at), parse_time(finished_at)
    before = [item for item in items if parse_time(item.observed_at) <= start]
    after = [item for item in items if parse_time(item.observed_at) >= end]
    used: list[PolicySnapshot] = []
    known = True
    for source in ("branch_protection", "rulesets"):
        first = [item for item in before if item.source == source][-1:]
        last = [item for item in after if item.source == source][:1]
        moment = {item.observed_at for item in (*first, *last)}
        between = [
            item for item in items
            if item.source == source and first and last
            and first[0].observed_at <= item.observed_at <= last[0].observed_at
        ]
        known &= len(moment) > 0 and bool(first and last)
        known &= len({frozenset(item.contexts) for item in between}) == 1
        used += between
    contexts = sorted({context for item in used for context in item.contexts}, key=str)
    return {
        "at_run": "KNOWN" if known else "UNKNOWN",
        "source": sorted({item.source for item in items}),
        "observed_at": sorted({item.observed_at for item in items}),
        "contexts": [{"context": name, "app_id": app} for name, app in contexts] if known else None,
    }


def observe_policy(
    transport: Transport, repository: str, branch: str, observed_at: str
) -> list[PolicySnapshot]:
    """Current required checks. An unreadable source gives no snapshot, never an empty one."""
    try:
        return _observe(_Pages(transport), repository, branch, observed_at)
    except (KeyError, TypeError, AttributeError):
        raise ContractError("malformed_metadata") from None


def _observe(pages: _Pages, repository: str, branch: str, observed_at: str) -> list[PolicySnapshot]:
    found = []
    path = f"repos/{repository}/branches/{branch}/protection"
    require_metadata(path)
    status, protection = pages.transport.get(path, {})
    if status == 404 and isinstance(protection, dict) and protection.get("message") == "Branch not protected":
        # GitHub's explicit answer that there is none. A plain "Not Found" can also mean no access.
        found.append(PolicySnapshot(observed_at, "branch_protection", ()))
    elif status == 200 and isinstance(protection, dict):
        required = protection.get("required_status_checks") or {}
        checks = required.get("checks") or []
        # Older answers list names without their source. That is not the same as no check.
        if {item["context"] for item in checks} >= set(required.get("contexts") or ()):
            found.append(PolicySnapshot(observed_at, "branch_protection", tuple(
                (item["context"], item.get("app_id")) for item in checks)))
    rules: list[Any] | None = []
    for page in range(1, MAX_PAGES + 1):
        part = pages.one(f"repos/{repository}/rules/branches/{branch}", per_page=str(PAGE), page=str(page))
        if not isinstance(part, list) or rules is None:
            rules = None
            break
        rules += part
        if len(part) < PAGE:
            break
    else:
        rules = None
    if rules is not None:
        found.append(PolicySnapshot(observed_at, "rulesets", tuple(
            (item["context"], item.get("integration_id"))
            for rule in rules if rule["type"] == "required_status_checks"
            for item in rule["parameters"]["required_status_checks"])))
    return found


def _file(pages: _Pages, path: str, run: Mapping[str, Any], missing: str, differs: str) -> Any:
    """A file as the run saw it, or None and a reason.

    A pull request run reads files from a merge commit that the metadata does not
    name. If base and head hold the same file, so does the merge. A run for
    pull_request_target reads the base.
    """
    links = run.get("pull_requests") or []
    base = links[0]["base"]["sha"] if len(links) == 1 else run["head_sha"]
    refs = {"pull_request": [run["head_sha"], base], "pull_request_review": [run["head_sha"], base],
            "pull_request_target": [base]}.get(run["event"], [run["head_sha"]])
    found = [pages.one(path, ref=ref) for ref in dict.fromkeys(refs)]
    if None in found:
        pages.incomplete.add(missing)
        return None
    if len({item.get("sha", item.get("content")) for item in found}) != 1:
        pages.incomplete.add(differs)
        return None
    return found[0]


def toolchain_channel(content: str) -> str | None:
    """The one typed field the collector reads from the toolchain file."""
    match = _CHANNEL.search(b64decode(content).decode("utf-8", "replace"))
    return match[1] if match else None


def _disagreements(
    run: Mapping[str, Any], jobs: list[dict[str, Any]], checks: list[dict[str, Any]],
    artifacts: list[dict[str, Any]],
) -> set[str]:
    """Statements in the metadata that cannot all be true."""
    found = set()
    if parse_time(run["updated_at"]) < parse_time(run["run_started_at"]):
        found.add("run_ends_before_start")
    if any(item["head_sha"] != run["head_sha"] for item in checks):
        found.add("check_from_another_commit")
    if any(item["status"] != "completed" and item["conclusion"] is not None for item in (run, *jobs, *checks)):
        found.add("conclusion_before_end")
    # A GitHub Actions job and its check run share an id.
    states = ("name", "status", "conclusion")
    by_id = {item["id"]: tuple(item[key] for key in states) for item in checks}
    if any(job["id"] in by_id and by_id[job["id"]] != tuple(job[key] for key in states) for job in jobs):
        found.add("job_and_check_differ")
    for item in artifacts:
        source = item.get("workflow_run") or {}
        if any(source.get(key) not in (None, run[key]) for key in ("id", "head_sha")):
            found.add("artifact_from_another_run")
        if source.get("repository_id") not in (None, run["repository"]["id"]):
            found.add("artifact_from_another_run")
    return found


def _attempt_artifacts(
    pages: _Pages, artifacts: list[dict[str, Any]], attempt: int, latest: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Keep only artifact rows that can be attributed to this attempt."""
    scoped = []
    unknown = False
    for item in artifacts:
        reported = (item.get("workflow_run") or {}).get("run_attempt")
        if reported is None:
            if latest == 1:
                scoped.append(item)
            else:
                unknown = True
        elif type(reported) is not int or not 1 <= reported <= latest:
            pages.contradictory.add("artifact_attempt_invalid")
        elif reported == attempt:
            scoped.append(item)
    return scoped, unknown


def _workflow(pages: _Pages, base: str, run: Mapping[str, Any]) -> dict[str, Any]:
    path = run["path"].split("@")[0]
    file = _file(pages, f"{base}/contents/{path}", run, "workflow_file_missing", "workflow_version_unknown")
    called = []
    for item in run.get("referenced_workflows") or ():
        where = item["path"].split("@")[0].split("/", 2)
        # A workflow from another repository keeps its commit; its bytes are not read here.
        same = "/".join(where[:2]).lower() == base.removeprefix("repos/").lower()
        body = pages.one(f"{base}/contents/{where[2]}", ref=item["sha"]) if same else None
        if body is None:
            pages.incomplete.add("called_workflow_missing")
        called.append({"path": where[2], "commit": item["sha"], "blob": body and body["sha"]})
    return {
        "id": run["workflow_id"], "path": path, "blob": file and file["sha"],
        "called": sorted(called, key=lambda item: str(item["path"])),
    }


def _pull_request(pages: _Pages, run: Mapping[str, Any]) -> dict[str, Any] | None:
    if run["event"] not in ("pull_request", "pull_request_target", "pull_request_review"):
        return None
    links = run.get("pull_requests") or []
    if len(links) != 1:
        # GitHub leaves this empty for forks and for closed pull requests.
        pages.incomplete.add("pull_request_unknown")
        return None
    link = links[0]
    if link["head"]["sha"] != run["head_sha"]:
        # GitHub shows the pull request as it is now, so this run may be for an older push.
        pages.incomplete.add("pull_request_at_another_commit")
    return {"number": link["number"], "base": link["base"]["sha"], "head": link["head"]["sha"]}


def _attempt(
    pages: _Pages, base: str, repository: Mapping[str, Any], run: Mapping[str, Any], latest: int,
    snapshots: Iterable[PolicySnapshot], earlier: list[Record], observed_at: str,
    refuse: Callable[[Any], None],
) -> Record:
    number, commit = run["run_attempt"], run["head_sha"]
    if not _COMMIT.match(commit):
        raise ContractError("schema_violation", "run/head_sha")
    jobs = pages.every("job", f"{base}/actions/runs/{run['id']}/attempts/{number}/jobs", "jobs")
    if len({job["name"] for job in jobs}) != len(jobs):
        pages.contradictory.add("duplicate_job")
    if any((job["run_id"], job["head_sha"], job["run_attempt"]) != (run["id"], commit, number) for job in jobs):
        pages.contradictory.add("job_from_another_attempt")
    checks = pages.every("check", f"{base}/commits/{commit}/check-runs", "check_runs", filter="all")
    artifacts = pages.every("artifact", f"{base}/actions/runs/{run['id']}/artifacts", "artifacts")
    pages.contradictory |= _disagreements(run, jobs, checks, artifacts)
    artifacts, unbound_artifacts = _attempt_artifacts(pages, artifacts, number, latest)
    if any(
        item["expired"] or item["expires_at"] and parse_time(item["expires_at"]) < parse_time(observed_at)
        for item in artifacts
    ):
        pages.incomplete.add("artifact_expired")
    if any(None in ((item.get("workflow_run") or {}).get(key) for key in ("id", "head_sha")) for item in artifacts):
        pages.incomplete.add("artifact_source_unknown")
    aside = _Pages(pages.transport)  # A repository without this file is not an incomplete collection.
    toolchain = _file(aside, f"{base}/contents/rust-toolchain.toml", run, "missing", "differs")
    pin = toolchain_channel(toolchain["content"]) if toolchain else None
    if run["status"] != "completed":
        pages.incomplete.add("run_not_finished")
    policy = policy_at(snapshots, run["run_started_at"], run["updated_at"])
    actor = run.get("actor")
    missing = [record for record in earlier if record["payload"]["collection"]["state"] != "COMPLETE"]
    if missing:
        pages.incomplete.add("earlier_attempt_incomplete")
    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "collector": {
            "version": VERSION, "api_version": API_VERSION, "page_size": PAGE,
            "config": ARTIFACT_ATTEMPT_CONFIG if latest > 1 and artifacts else payload_digest(_CONFIG),
        },
        "observed_at": observed_at,
        "repository": {"id": repository["id"], "name": repository["full_name"]},
        "workflow": _workflow(pages, base, run),
        "run": {
            "id": run["id"], "attempt": number, "latest_attempt": latest, "event": run["event"],
            "status": run["status"], "conclusion": run["conclusion"],
            "started_at": run["run_started_at"], "updated_at": run["updated_at"],
            "actor": {"id": actor["id"], "type": actor["type"]} if actor else None,
        },
        "commit": commit,
        "tree": (run.get("head_commit") or {}).get("tree_id"),
        "pull_request": _pull_request(pages, run),
        "jobs": sorted((
            {
                "id": job["id"], "name": job["name"], "status": job["status"],
                "conclusion": job["conclusion"], "runner_labels": sorted(job["labels"]),
                "steps": _steps(job),
            } for job in jobs), key=lambda job: int(job["id"])),
        "checks": sorted((
            {
                "id": item["id"], "name": item["name"], "app_id": (item["app"] or {}).get("id"),
                "head": item["head_sha"], "status": item["status"], "conclusion": item["conclusion"],
            } for item in checks), key=lambda item: int(item["id"])),
        "artifacts": sorted((
            {
                "id": item["id"], "name": item["name"], "digest": item.get("digest"),
                "bytes": item["size_in_bytes"], "expired": item["expired"],
                "expires_at": item["expires_at"],
            } for item in artifacts), key=lambda item: int(item["id"])),
        "policy": policy,
        "toolchain": {"rust": pin},
        "pages": pages.log,
        "earlier_attempts": [
            {
                "attempt": record["payload"]["run"]["attempt"],
                "conclusion": record["payload"]["run"]["conclusion"],
                "receipt": record["envelope"]["digest"],
            } for record in earlier
        ],
        "unavailable": sorted({
            *UNAVAILABLE,
            *(("artifact_attempt",) if unbound_artifacts else ()),
            *(() if policy["at_run"] == "KNOWN" else ("policy_at_run",)),
            # The commit a pull request run tested is a merge that metadata does not name.
            *(("merge_commit",) if run["event"] == "pull_request" else ()),
        }),
        "logs": "NOT_READ",
    }
    state = "CONTRADICTORY" if pages.contradictory else "INCOMPLETE" if pages.incomplete else "COMPLETE"
    payload["collection"] = {
        "state": state, "problems": sorted(pages.contradictory | pages.incomplete)
    }
    refuse(payload)
    return seal(
        kind="ci_receipt.receipt",
        subject_id=f"github:{repository['id']}:workflow:{run['workflow_id']}:run:{run['id']}:attempt:{number}",
        payload=payload,
        purpose="evidence",
        actor={"id": "tool:ci-collector", "role": "producer"},
        policy_epoch=0,
        created_at=observed_at,
        inputs=[reference("earlier_attempt", record) for record in earlier],
        outcome="NO_DECISION",
        reasons=["collected_metadata_only", f"collection_{state.lower()}"],
        invalidated_by=["artifact_expired", "newer_attempt", "policy_changed", "source_commit_changed"],
    )


def _identity(run: Mapping[str, Any]) -> tuple[Any, ...]:
    """What a retry never changes."""
    return (run["id"], run["repository"]["id"], run["repository"]["full_name"].lower(),
            run["workflow_id"], run["path"], run["event"], run["head_sha"],
            (run.get("head_commit") or {}).get("tree_id"))


def _state(run: Mapping[str, Any]) -> tuple[Any, ...]:
    return (run["run_attempt"], run["status"], run["conclusion"], run["run_started_at"], run["updated_at"])


def collect(
    transport: Transport, repository: str, run_id: int, *, observed_at: str,
    snapshots: Iterable[PolicySnapshot] = (), refuse: Callable[[Any], None],
) -> list[Record]:
    """One receipt per attempt, oldest first. ``refuse`` raises on content that must not be stored.

    An attempt GitHub no longer returns raises ``attempt_unavailable``: dropping
    it silently would let a retry hide an earlier failure.
    """
    base = f"repos/{repository}"
    snapshots = tuple(snapshots)
    first = _Pages(transport)
    about, latest = first.one(base), first.one(f"{base}/actions/runs/{run_id}")
    if about is None or latest is None:
        raise ContractError("run_unavailable")
    receipts: list[Record] = []
    try:
        last_number = latest["run_attempt"]
        if about["full_name"].lower() != repository.lower():
            raise ContractError("wrong_run")
        if type(last_number) is not int or last_number < 1:
            raise ContractError("malformed_metadata")
        for number in range(1, last_number + 1):
            pages = _Pages(transport)
            run = pages.one(f"{base}/actions/runs/{run_id}/attempts/{number}")
            if run is None:
                raise ContractError("attempt_unavailable")
            if (run["id"], run["repository"]["id"], run["run_attempt"]) != (run_id, about["id"], number) \
                    or _identity(run) != _identity(latest):
                raise ContractError("wrong_run")
            if number == last_number and _state(run) != _state(latest):
                raise ContractError("run_changed_while_reading")
            receipts.append(_attempt(
                pages, base, about, run, last_number, snapshots, list(receipts),
                observed_at, refuse,
            ))
        again = first.one(f"{base}/actions/runs/{run_id}")
        if again is None:
            raise ContractError("run_unavailable")
        if _identity(again) != _identity(latest) or _state(again) != _state(latest) or any(
            (again.get(key) or []) != (latest.get(key) or []) for key in ("pull_requests", "referenced_workflows")
        ):
            # A retry began or a job ended meanwhile. Receipts from before it would hide that.
            raise ContractError("run_changed_while_reading")
    except ContractError:
        raise
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise ContractError("malformed_metadata") from None
    return receipts
