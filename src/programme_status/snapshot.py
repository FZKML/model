"""One pinned view of GitHub, checked against a local clone.

GitHub says what was merged. Only the clone says what is on the base commit. Where the two
disagree, or a commit is missing, the snapshot keeps that instead of choosing.
"""

import re
import subprocess
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, load, loads, parse_time, reference, seal

PLAN = "programme_status.plan"
SNAPSHOT = "programme_status.snapshot"
ACTOR = {"id": "tool:programme_status", "role": "producer"}
PAGE = 100
COLLECTOR = "src/ci_collector"

_DIFF = ("diff", "--no-ext-diff", "--no-textconv")
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_PAGE = re.compile(r"(issues|pulls)-([1-9][0-9]{0,3})\.json\Z")
_ISSUE = {"number", "state", "is_pull"}
_PULL = {"number", "state", "merged", "base", "head", "merge_commit", "links"}
_LINK = re.compile(r"https?://(?!github\.com/FZKML/model(?:[/)\s]|\Z))", re.I)
_PRIVATE = re.compile(
    r"[\w.+-]+@[\w-]+\.\w|drive\.google|docs\.google|-----BEGIN|gh[opsur]_\w{8}|github_pat_|A[KS]IA[0-9A-Z]{8}|\bsk-\w{8}", re.I
)


class Repository:
    """Read-only questions to one local clone."""

    def __init__(self, root: Path) -> None:
        self.root = root
        if self._git("rev-parse", "--is-shallow-repository").strip() != b"false":
            raise ContractError("shallow_history")
        self.ancestors = cache(self._ancestors)

    def _git(self, *arguments: str, data: bytes = b"") -> bytes:
        done = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(self.root), *arguments], input=data, capture_output=True, check=False
        )
        if done.returncode:
            raise ContractError("git_failed")
        return done.stdout

    def known(self, commits: Iterable[str]) -> set[str]:
        wanted = sorted(set(commits))
        lines = self._git("cat-file", "--batch-check=%(objectname) %(objecttype)", data="\n".join([*wanted, ""]).encode())
        found = {tuple(line.split()) for line in lines.decode().splitlines()}
        return {commit for commit in wanted if (commit, "commit") in found}

    def _ancestors(self, commit: str) -> frozenset[str]:
        return frozenset(self._git("rev-list", commit).decode().split())

    def same_code(self, left: str, right: str, path: str) -> bool:
        """Whether everything under ``path`` but its Markdown is the same."""
        return not self._git("diff", "--name-only", left, right, "--", path, ":(exclude,glob)**/*.md")

    def replayed(self, old: str, new: str) -> bool:
        """Whether merge ``new`` brought every change of merge ``old``: commit by commit, or as one."""
        wanted = self._patches(old)
        return bool(wanted) and wanted <= self._patches(new) or self._whole(old) in self._patches(new) | {self._whole(new)}

    def committed_at(self, commit: str) -> str:
        seconds = int(self._git("show", "-s", "--format=%ct", commit))
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def squashed(self, head: str, commit: str) -> bool:
        """Whether ``commit`` has exactly the changes of the branch that ended at ``head``."""
        try:
            start = self._git("merge-base", head, f"{commit}^").decode().strip()
            return self._ids(self._git(*_DIFF, start, head)) == {self._whole(commit)}
        except ContractError:
            return False  # Unrelated histories, or nothing changed.

    def _patches(self, merge: str) -> set[str]:
        return self._ids(self._git("log", "-p", "--no-merges", "--no-ext-diff", "--no-textconv", f"{merge}^1..{merge}"))

    def _whole(self, merge: str) -> str:
        found = self._ids(self._git(*_DIFF, f"{merge}^1", merge))
        if len(found) != 1:
            raise ContractError("empty_change")
        return found.pop()

    def _ids(self, patch: bytes) -> set[str]:
        return {line.split()[0] for line in self._git("patch-id", "--verbatim", data=patch).decode().splitlines()}


def read_exports(folder: Path) -> dict[str, Any]:
    """The pages that ``export.sh`` wrote. A gap, a missing last page or an extra field refuses them all."""
    pages: dict[str, dict[int, list[Any]]] = {"issues": {}, "pulls": {}}
    for path in folder.iterdir():
        if name := _PAGE.match(path.name):
            pages[name[1]][int(name[2])] = loads(path.read_bytes())
    issues, pulls = (_whole(pages[kind], fields) for kind, fields in (("issues", _ISSUE), ("pulls", _PULL)))
    if {item["number"] for item in issues if item["is_pull"]} != {item["number"] for item in pulls}:
        raise ContractError("inconsistent_export")
    checks: dict[str, str] = {}
    for item in _rows(loads((folder / "checks.json").read_bytes()), {"commit", "conclusions"}):
        if item["commit"] in checks:
            raise ContractError("duplicate_entry")
        checks[item["commit"]] = _outcome(item["conclusions"])
    conflicts = _rows(loads((folder / "conflicts.json").read_bytes()), {"number", "conflict"})
    return {
        "issues": [item for item in issues if not item["is_pull"]], "pulls": pulls, "checks": checks,
        "conflicts": {item["number"]: item["conflict"] for item in conflicts},
    }


def _whole(pages: Mapping[int, list[Any]], fields: Collection[str]) -> list[dict[str, Any]]:
    if sorted(pages) != list(range(1, len(pages) + 1)) or not pages:
        raise ContractError("incomplete_pages")
    sizes = [len(pages[number]) for number in sorted(pages)]
    # A full last page may have had a successor. The exporter then writes an empty one.
    if any(size != PAGE for size in sizes[:-1]) or sizes[-1] >= PAGE:
        raise ContractError("incomplete_pages")
    items = [item for number in sorted(pages) for item in _rows(pages[number], fields)]
    if len({item["number"] for item in items}) != len(items):
        raise ContractError("duplicate_entry")
    return sorted(items, key=lambda item: int(item["number"]))


def _rows(value: Any, fields: Collection[str]) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ContractError("schema_violation")
    # Titles, bodies and names have no field here, so they cannot get in by accident.
    if any(item.keys() != set(fields) for item in value):
        raise ContractError("unknown_field")
    if any("number" in item and type(item["number"]) is not int for item in value):
        raise ContractError("schema_violation")
    return value


def _outcome(conclusions: Any) -> str:
    if not isinstance(conclusions, list) or not conclusions:
        return "UNKNOWN"
    if any(item in ("failure", "timed_out", "startup_failure") for item in conclusions):
        return "FAILED"
    if None in conclusions:
        return "PENDING"
    return "PASSED" if set(conclusions) == {"success"} else "UNKNOWN"


def seal_plan(payload: Any) -> Record:
    """The plan is prose by people, so it is the one place where private text could enter."""
    try:
        issues, pairs, as_of = payload["issues"], payload["replacements"], payload["as_of"]
        decisions = payload.get("decisions", [])
        texts = [item[key] or "" for item in issues for key in ("title", "exists", "blocker", "next_action")]
        texts += [item.get("real_evidence") or "" for item in issues] + [item["title"] for item in decisions]
        numbers, replaced = [item["issue"] for item in issues], [item["pull"] for item in pairs]
        if any(_PRIVATE.search(text) or _LINK.search(text) for text in texts):
            raise ContractError("private_text")
    except (AttributeError, KeyError, TypeError):
        raise ContractError("schema_violation") from None
    if len({item["decision"] for item in decisions}) != len(decisions) or len(set(numbers)) != len(numbers) or len(set(replaced)) != len(replaced):
        raise ContractError("duplicate_entry")
    return seal(
        kind=PLAN, subject_id="programme:plan", payload=payload, purpose="governance", actor=ACTOR, policy_epoch=0,
        created_at=as_of,
    )


def required_commits(exports: Mapping[str, Any], base: str) -> dict[str, list[str]]:
    """Collect exact objects needed to replay the export, including off-base merges."""
    if not isinstance(base, str) or not _SHA.fullmatch(base):
        raise ContractError("moving_reference")
    commits = {base: ["base"]}
    for item in exports["pulls"]:
        uses = [("head", item["head"])]
        if item["merged"]:
            uses.append(("merge", item["merge_commit"]))
        for role, commit in uses:
            if not isinstance(commit, str) or not _SHA.fullmatch(commit):
                raise ContractError("invalid_commit")
            commits.setdefault(commit, []).append(f"pull:{item['number']}:{role}")
    return commits


def missing_objects(exports: Mapping[str, Any], repository: Repository, base: str) -> list[dict[str, Any]]:
    """Preview fetch arguments without fetching, updating refs or executing exported data."""
    wanted = required_commits(exports, base)
    return [
        {"commit": commit, "uses": sorted(wanted[commit]),
         "fetch_args": ["--no-tags", "origin", f"{commit}:refs/audit/programme/{commit}"]}
        for commit in sorted(wanted.keys() - repository.known(wanted))
    ]


def capture(
    exports: Mapping[str, Any], repository: Repository, *, name: str, branch: str, base: str, captured_at: str, plan: Record,
    acceptances: Iterable[Mapping[str, Any]] = (), controls: tuple[bytes, bytes] | None = None, levels: Iterable[bytes] = (),
) -> Record:
    """Seal what GitHub said and what the clone shows. ``base`` is a full commit id: a branch name would move."""
    known = repository.known(required_commits(exports, base))
    if base not in known:
        raise ContractError("unknown_commit")
    committed_at = repository.committed_at(base)
    if parse_time(captured_at) < parse_time(committed_at):
        raise ContractError("captured_before_base")  # One of the two is not what it says.
    reachable = repository.ancestors(base)
    numbers = {item["number"] for item in exports["issues"]}
    by_number = {item["number"]: item for item in exports["pulls"]}
    replaced = {item["pull"]: item["by"] for item in plan["payload"]["replacements"]}
    if not {*replaced, *replaced.values()} <= by_number.keys():
        raise ContractError("unknown_pull")

    def on_base(item: Mapping[str, Any]) -> bool | None:
        ends = [item["head"], *([item["merge_commit"]] if item["merged"] else [])]
        if any(commit in reachable for commit in ends):
            return True
        return False if all(commit in known for commit in ends) else None

    def replacement(item: Mapping[str, Any]) -> dict[str, Any] | None:
        by = replaced.get(item["number"])
        if by is None:
            return None
        later = by_number[by]
        ready = item["merged"] and later["merged"] and {item["merge_commit"], later["merge_commit"]} <= known
        return {"by": by, "proven": bool(
            ready and later["merge_commit"] in reachable and repository.replayed(item["merge_commit"], later["merge_commit"])
        )}

    # A squash leaves one new commit, so what was merged into that branch before is on the base without its commits.
    squashes = [
        item for item in exports["pulls"]
        if item["merged"] and item["merge_commit"] in reachable and item["head"] in known and item["head"] not in reachable
        and repository.squashed(item["head"], item["merge_commit"])
    ]

    def carried_by(item: Mapping[str, Any]) -> int | None:
        if not item["merged"] or on_base(item) is not False:
            return None
        return next((later["number"] for later in squashes if item["merge_commit"] in repository.ancestors(later["head"])), None)

    def after_base(item: Mapping[str, Any]) -> bool:
        merge = item["merge_commit"]
        return bool(item["merged"] and merge in known and merge != base and base in repository.ancestors(merge))

    pulls = [{
        "number": item["number"],
        "state": "MERGED" if item["merged"] else item["state"].upper(),
        "base_branch": item["base"],
        "head_commit": item["head"],
        "merge_commit": item["merge_commit"] if item["merged"] else None,
        "head_checks": exports["checks"].get(item["head"], "UNKNOWN"),
        "merge_checks": exports["checks"].get(item["merge_commit"], "UNKNOWN") if item["merged"] else "UNKNOWN",
        "conflict": exports["conflicts"].get(item["number"]),
        "issues": sorted({link for link in item["links"] if link in numbers}),
        "on_base": on_base(item),
        "replacement": replacement(item),
        "carried_by": carried_by(item),
        "after_base": after_base(item),
    } for item in exports["pulls"]]

    def covers(claim: Mapping[str, Any]) -> bool:
        if claim["commit"] not in reachable:
            return False
        seen = repository.ancestors(claim["commit"])

        def included(item: Mapping[str, Any]) -> bool:
            by = item["replacement"]["by"] if item["replacement"] and item["replacement"]["proven"] else item["carried_by"]
            if by is not None:  # What replaced it may be linked to another issue.
                return by_number[by]["merge_commit"] in seen
            return not item["on_base"] or (item["merge_commit"] or item["head_commit"]) in seen or item["head_commit"] in seen

        return all(included(item) for item in pulls if claim["issue"] in item["issues"])

    everything = numbers | by_number.keys()
    missing = sorted(set(range(1, max(everything, default=0) + 1)) - everything)
    matrix, sources = _controls(controls, repository, base, reachable)
    standing = [_level(data, base) for data in levels]
    return seal(
        kind=SNAPSHOT, subject_id=f"programme:snapshot:{base}", purpose="evidence", actor=ACTOR, policy_epoch=0,
        created_at=captured_at, inputs=[reference("plan", plan), *sources, *(source for _, source in standing)],
        outcome="NO_DECISION", reasons=["recorded_state_only"], invalidated_by=["base_moved", "input_changed"],
        payload={
            "schema_version": "1.1.0",
            "repository": name,
            "captured_at": captured_at,
            "base": {"branch": branch, "commit": base, "checks": exports["checks"].get(base, "UNKNOWN"), "committed_at": committed_at},
            "coverage": {
                "complete": not missing,
                "missing_numbers": missing,
                "unresolved_links": [item["number"] for item in exports["pulls"] if not set(item["links"]) <= numbers],
            },
            "issues": [{"number": item["number"], "state": item["state"].upper()} for item in exports["issues"]],
            "pulls": pulls,
            "acceptances": [{**claim, "covers": covers(claim)} for claim in acceptances],
            "controls": matrix,
            "levels": [level for level, _ in standing],
        },
    )


def _controls(
    pair: tuple[bytes, bytes] | None, repository: Repository, base: str, reachable: Collection[str]
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """Keep what the collector passed apart from what only its switched-off code passed."""
    if pair is None:
        return None, []
    records = [load(data) for data in pair]
    for record, adapter in zip(records, ("ci_controls.collector:", "ci_controls.evidence:"), strict=True):
        if record["envelope"]["kind"] != "verdict.control_matrix" or not record["payload"]["subject"]["adapter"].startswith(adapter):
            raise ContractError("wrong_matrix")
    commits = {record["payload"]["subject"]["commit"] for record in records}
    if len(commits) != 1:
        raise ContractError("wrong_matrix")
    commit = commits.pop()
    used, prepared = ({item["id"]: item["status"] for item in record["payload"]["controls"]} for record in records)
    waiting = {key for key, status in used.items() if status == "NOT_ASSESSED"}
    ready = {key for key in waiting if prepared.get(key) == "PASSED"}
    return {
        "commit": commit,
        "current": commit in reachable and repository.same_code(commit, base, COLLECTOR),
        "exercised": sorted(key for key, status in used.items() if status == "PASSED"),
        "failed": sorted(used.keys() - waiting - {key for key, status in used.items() if status == "PASSED"}),
        "prepared_only": sorted(ready),
        "not_assessed": sorted(waiting - ready),
        "records": [record["envelope"]["digest"] for record in records],
    }, [reference("control_matrix", record) for record in records]


def _level(data: bytes, base: str) -> tuple[dict[str, Any], dict[str, str]]:
    record = load(data)
    if record["envelope"]["kind"] != "readiness.status":
        raise ContractError("wrong_status")
    payload = record["payload"]
    parse_time(payload["as_of"])
    return {
        "product": payload["product"], "domain": payload["domain"], "effective_level": payload["effective_level"],
        "as_of": payload["as_of"], "current": payload["commits"]["model"] == base, "record": record["envelope"]["digest"],
    }, reference("readiness_status", record)
