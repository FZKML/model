"""Judge one receipt against required contexts and the workflow contract."""

from collections.abc import Mapping
from typing import Any

from fzkml_common import ContractError, Record, payload_digest, reference, seal, verify

from .acceptance import NOT_PUBLISHED, Acceptance, Verdict, verdict
from .collect import artifact_attempt_unknown
from .patch import Patch, scope


def expectation(job: Mapping[str, Any], event: str, lanes: Mapping[str, bool] | None) -> str:
    """Same rule as ``adapters.core.expectation``; tests hold the two together."""
    if event in job["runs_on"]:
        return "RUNS"
    if event not in job["may_run_on"]:
        return "SKIPS"
    if event == "pull_request" and lanes is not None and job["lane"] in lanes:
        return "RUNS" if lanes[job["lane"]] else "SKIPS"
    return "UNKNOWN"


def _bound(receipt: dict[str, Any], contract: Mapping[str, Any] | None) -> bool:
    """The contract describes exactly the workflow bytes that this run used."""
    if contract is None:
        return False
    workflow = receipt["workflow"]
    called = {item["path"]: item["blob"] for item in contract["called"]}
    used = {item["path"]: item["blob"] for item in workflow["called"]}
    return (
        contract["repository"].lower() == receipt["repository"]["name"].lower()
        and contract["workflow"]["path"] == workflow["path"]
        and contract["workflow"]["blob"] == workflow["blob"]
        and used == called
    )


def _jobs(
    receipt: dict[str, Any], contract: Mapping[str, Any], lanes: Mapping[str, bool] | None
) -> list[dict[str, Any]]:
    seen = {job["name"]: job["conclusion"] for job in receipt["jobs"]}
    rows = []
    for spec in contract["jobs"]:
        name, expected = spec["name"], expectation(spec, receipt["run"]["event"], lanes)
        present = name in seen
        conclusion = seen.get(name)
        # An uncalled lane appears once, skipped, under its caller's name.
        if not present and seen.get(spec["caller"]) == "skipped":
            present, conclusion = True, "skipped"
        if not present:
            state = "AS_EXPECTED" if expected == "SKIPS" else "MISSING"
        elif conclusion == "failure":
            state = "FAILED"
        elif conclusion == "success":
            state = "UNEXPECTED" if expected == "SKIPS" else "AS_EXPECTED"
        elif conclusion == "skipped":
            state = {"SKIPS": "AS_EXPECTED", "RUNS": "UNEXPECTED", "UNKNOWN": "UNEXPLAINED"}[expected]
        else:
            state = "UNDECIDED"
        rows.append({"name": name, "expected": expected, "conclusion": conclusion, "state": state})
    names = {spec["name"] for spec in contract["jobs"]}
    callers = {spec["caller"] for spec in contract["jobs"]}
    rows += [
        {"name": name, "expected": "UNKNOWN", "conclusion": conclusion,
         "state": "FAILED" if conclusion == "failure" else "UNEXPECTED"}
        for name, conclusion in seen.items()
        if name not in names and not (name in callers and conclusion == "skipped")
    ]
    return sorted(rows, key=lambda row: str(row["name"]))


def _trusted(receipt: dict[str, Any], required: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        check for check in receipt["checks"]
        if check["name"] == required["context"] and check["head"] == receipt["commit"]
        and check["app_id"] is not None and required["app_id"] in (None, check["app_id"])
    ]


def _context(
    receipt: dict[str, Any], required: Mapping[str, Any], specs: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    name = required["context"]
    named = any(check["name"] == name for check in receipt["checks"])
    trusted = _trusted(receipt, required)
    own = {job["id"] for job in receipt["jobs"] if job["name"] == name}
    if own and not any(check["id"] in own for check in trusted):
        wrong_source = any(check["id"] in own for check in receipt["checks"])
        return {"context": name, "state": "WRONG_SOURCE" if wrong_source else "MISSING", "check": None}
    if not trusted:
        return {"context": name, "state": "WRONG_SOURCE" if named else "MISSING", "check": None}
    # A GitHub Actions job and its check run share an id, so this run's own job wins.
    check = max(trusted, key=lambda item: (item["id"] in own, item["id"]))
    spec, conclusion = specs.get(name), check["conclusion"]
    if conclusion == "success":
        state = "SATISFIED"
    elif conclusion == "failure":
        state = "FAILED"
    elif conclusion == "skipped":
        # GitHub lets a skipped required check merge. It is still not a pass.
        skips = spec is not None and expectation(spec, receipt["run"]["event"], None) == "SKIPS"
        state = "NOT_APPLICABLE" if skips else "UNEXPLAINED_SKIP"
    else:
        state = "UNDECIDED"
    return {"context": name, "state": state, "check": check["id"]}


def _patch_reasons(
    receipt: dict[str, Any], tested: Patch | None, current: Patch | None, head: str | None, base: str | None
) -> set[str]:
    reasons = set()
    name, link = receipt["repository"]["name"], receipt["pull_request"]
    if tested is None:
        reasons.add("tested_patch_unknown")
    elif not tested.checked().of(name, link["base"], link["head"]):
        reasons.add("patch_of_another_subject")
    if current is None:
        reasons.add("current_patch_unknown")
    elif not current.checked().of(name, base or current.base, head or current.head):
        reasons.add("patch_of_another_subject")
    if tested and current and tested.digest != current.digest:
        reasons.add("stale_patch")
    return reasons


def decide(
    record: Record,
    *,
    created_at: str,
    contract: Mapping[str, Any] | None = None,
    other_contracts: Mapping[str, Mapping[str, Any]] | None = None,
    lanes: Mapping[str, bool] | None = None,
    current_head: str | None = None,
    current_base: str | None = None,
    expected_artifacts: Mapping[str, str] | None = None,
    tested_patch: Patch | None = None,
    current_patch: Patch | None = None,
    expected_scope: str | None = None,
    acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """PASS, FAIL or NO_DECISION for one attempt.

    ``other_contracts`` describe the repository's other workflows, so that a
    required context skipped there can be explained. ``current_head`` is the
    head being qualified and ``current_base`` the commit its pull request would
    merge into now; leaving one out means freshness is unknown.
    ``expected_artifacts`` maps names to digests that GitHub must report.

    A pull request run also needs ``tested_patch`` for the receipt's base and
    head, ``current_patch`` for the pull request now, and ``expected_scope``, the
    ``scope`` that the caller requires. GitHub's metadata has no patch digest.
    """
    verify(record)
    if record["envelope"]["kind"] != "ci_receipt.receipt":
        raise ContractError("unknown_kind")
    receipt = record["payload"]
    collection = receipt["collection"]["state"]
    if (collection == "COMPLETE") != (not receipt["collection"]["problems"]) \
            or collection == "COMPLETE" and receipt["run"]["status"] != "completed" \
            or [item["attempt"] for item in receipt["earlier_attempts"]] \
            != list(range(1, receipt["run"]["attempt"])):
        # An intact envelope around a receipt that contradicts itself.
        raise ContractError("contradictory_receipt")
    reasons: set[str] = set()
    if collection != "COMPLETE":
        reasons |= {f"collection_{collection.lower()}", *receipt["collection"]["problems"]}
    if receipt["run"]["conclusion"] != "success":
        # Green jobs do not outvote the run's own conclusion.
        reasons.add("run_not_successful")

    jobs: list[dict[str, Any]] = []
    bound = _bound(receipt, contract)
    # Another workflow's contract only counts when it was read at this very commit.
    usable = [
        other for path, other in (other_contracts or {}).items()
        if other["revision"] == receipt["commit"] and path != receipt["workflow"]["path"]
    ]
    if bound and contract is not None:
        usable.append(contract)
    named = [job for item in usable for job in item["jobs"]]
    # A name that two workflows use explains nothing.
    specs = {job["name"]: job for job in named if sum(x["name"] == job["name"] for x in named) == 1}
    if bound and contract is not None:
        jobs = _jobs(receipt, contract, lanes)
        reasons |= {
            {"FAILED": "job_failed", "MISSING": "job_missing", "UNEXPECTED": "job_unexpected",
             "UNEXPLAINED": "job_skip_unexplained", "UNDECIDED": "job_undecided"}[job["state"]]
            for job in jobs if job["state"] != "AS_EXPECTED"
        }
    else:
        reasons.add("contract_unknown")

    contexts: list[dict[str, Any]] = []
    if receipt["policy"]["contexts"] is None:
        reasons.add("policy_at_run_unknown")
    else:
        contexts = [_context(receipt, item, specs) for item in receipt["policy"]["contexts"]]
        reasons |= {
            f"context_{item['state'].lower()}" for item in contexts
            if item["state"] not in ("SATISFIED", "NOT_APPLICABLE")
        }
        if not any(item["state"] == "SATISFIED" for item in contexts):
            reasons.add("no_required_context_satisfied")
    # Check ids grow, so a higher one is a later result of the same required check.
    others = [
        (check, item["check"])
        for required, item in zip(receipt["policy"]["contexts"] or (), contexts, strict=True)
        for check in _trusted(receipt, required) if item["check"] is not None and check["id"] != item["check"]
    ]
    if any(check["conclusion"] != "success" and check["id"] > used for check, used in others):
        reasons.add("newer_check_not_successful")
    apps = {check["id"]: check["app_id"] for check in receipt["checks"]}
    if any(check["conclusion"] != "success" and check["app_id"] != apps[used] for check, used in others):
        # Not a retry: two apps answer for one required name, and they disagree.
        reasons.add("required_check_contradictory")
    if current_head is None:
        reasons.add("head_freshness_unknown")
    elif current_head != receipt["commit"]:
        reasons.add("stale_head")
    if receipt["pull_request"] is not None:
        if current_base is None:
            reasons.add("base_freshness_unknown")
        elif current_base != receipt["pull_request"]["base"]:
            reasons.add("stale_base")
        reasons |= _patch_reasons(receipt, tested_patch, current_patch, current_head, current_base)
        if expected_scope is None:
            reasons.add("scope_unknown")
    ran = scope(receipt)
    if expected_scope not in (None, ran):
        reasons.add("scope_changed")
    artifacts = receipt["artifacts"]
    if expected_artifacts and artifact_attempt_unknown(receipt):
        reasons.add("artifact_attempt_unknown")
    for name, digest in (expected_artifacts or {}).items():
        reported = [item["digest"] for item in artifacts if item["name"] == name]
        if len(reported) != 1:
            reasons.add("artifact_missing" if not reported else "artifact_ambiguous")
        elif reported[0] != digest:
            reasons.add("artifact_digest_mismatch")
    if receipt["run"]["attempt"] != receipt["run"]["latest_attempt"]:
        reasons.add("newer_attempt_exists")

    basis: list[dict[str, str]] = []
    if not isinstance(acceptance, Verdict):
        accepted = verdict(record, acceptance)
    elif acceptance.now != created_at:
        # An expired verdict would look valid at an earlier time than the decision's own.
        accepted = "NOT_OBTAINED"
        reasons.add("verdict_checked_at_another_time")
    else:
        basis = acceptance.basis(record)
        accepted = "OBTAINED" if basis else "NOT_OBTAINED"
    failed = any(item["state"] == "FAILED" for item in (*jobs, *contexts))
    if collection == "CONTRADICTORY":
        outcome = "NO_DECISION"
    elif failed:
        # A completed failure is a fact about this attempt. More metadata cannot undo it.
        outcome = "FAIL"
    elif reasons:
        outcome = "NO_DECISION"
    elif accepted == "OBTAINED":
        outcome = "PASS"
    else:
        outcome = "NO_DECISION"
    if accepted != "OBTAINED":
        reasons.add("independent_acceptance_missing")
    earlier = [
        item["attempt"] for item in receipt["earlier_attempts"] if item["conclusion"] != "success"
    ]
    if earlier:
        reasons.add("earlier_attempt_failed")
    # The same for a required check that another workflow retried.
    if any(check["conclusion"] == "failure" and check["id"] < used for check, used in others):
        reasons.add("earlier_check_failed")
    if outcome == "PASS":
        reasons.add("required_contexts_accepted")
        if not basis:  # Another kind of acceptance, which a later reader cannot look up.
            reasons.add("verdict_not_named")
    link = receipt["pull_request"]
    return seal(
        kind="ci_receipt.decision",
        subject_id=record["envelope"]["subject"]["id"],
        payload={
            "schema_version": "1.1.0",
            "receipt": record["envelope"]["digest"],
            "subject": {
                "repository": receipt["repository"]["name"],
                "base": link and link["base"],
                "head": receipt["commit"],
                # Only a digest for exactly this base and head is one of this subject.
                "patch": tested_patch.digest if link and tested_patch
                and tested_patch.of(receipt["repository"]["name"], link["base"], link["head"]) else None,
                "scope": ran,
            },
            "contract": payload_digest(dict(contract)) if contract is not None else None,
            "collection": collection,
            "contexts": contexts,
            "jobs": jobs,
            "earlier_failures": earlier,
            "independent_acceptance": accepted,
        },
        purpose="evidence",
        actor={"id": "tool:ci-collector", "role": "producer"},
        policy_epoch=record["envelope"]["policy_epoch"],
        created_at=created_at,
        inputs=[reference("receipt", record), *basis],
        outcome=outcome,
        reasons=reasons,
        invalidated_by=["base_changed", "contract_changed", "input_changed", "newer_attempt",
                        "patch_changed", "policy_changed", "scope_changed", "source_commit_changed",
                        *(["verdict_expired", "verdict_revoked"] if accepted == "OBTAINED" else [])],
    )
