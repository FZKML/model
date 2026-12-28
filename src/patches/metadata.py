"""Title and text for a pull request, built from a proposal record alone. Opens nothing."""

import re

from fzkml_common import ContractError, Record, verify

_TITLE = 72
_VERBS = {
    "repair": "Repair", "feature": "Add", "refactor": "Refactor", "documentation": "Document",
    "dependency_update": "Update",
}


def _code(text: str) -> str:
    """Text from a record, shown as it is. Nothing in it can link, mention, close or format."""
    flat = " ".join(re.sub(r"[^\x20-\x7e]", "?", text).split())
    longest = max((len(run) for run in re.findall("`+", flat)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {flat} {fence}"


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {_code(item)}" for item in items) or "- None recorded"


def pull_request(proposal: Record, issue: int) -> dict[str, str]:
    """``title`` and ``body`` in the shape of this repository's template. Only for a proposal that was shown to work."""
    verify(proposal)
    payload = proposal["payload"]
    if proposal["envelope"]["kind"] != "repair.proposal" or payload["status"] != "PROPOSED":
        raise ContractError("not_proposed")
    if type(issue) is not int or issue < 1:
        raise ContractError("schema_violation")
    # Older proposals did not say their kind, and were all repairs.
    kind, paths = payload.get("kind", "repair"), [item["path"] for item in payload["files"]]
    tests, evidence = payload["failure"]["tests"] if payload["failure"] else [], payload["evidence"]
    # Older proposals did not record this.
    checked = payload.get("tests")
    about = tests if kind == "repair" else paths
    title = f"{_VERBS[kind]} {about[0]}{f' and {len(about) - 1} more' if len(about) > 1 else ''}"
    if len(title) > _TITLE:
        what = "failing test" if kind == "repair" else "file"
        title = f"{_VERBS[kind]} {len(about)} {what}{'s' if len(about) > 1 else ''}"
    if evidence is None:
        how = "No test was run. Only documentation changes."
    elif evidence["boundary"] == "mock":
        how = "**No test was really run.** The worker was a mock."
    else:
        how = f"Tests ran in a worker. Isolation: {evidence['boundary']}."
    found = [f"{item['path']}: {item['finding']} ({item['count']})" for item in checked["findings"]] if checked else []
    old_tests = checked["original"]["result"] if checked and checked["original"] else (
        "existing tests were not changed" if checked else "not recorded")
    body = f"""## Issue

Refs #{issue}

## What changes

{_bullets([f"{item['path']} ({item['change']})" for item in payload["files"]])}

## Evidence

{how}

| | |
|---|---|
| Base commit | `{payload["base_sha"]}` |
| Proposed tree | `{payload["new_tree"]}` |
| Diff | `{payload["diff"]["digest"]}`, {payload["diff"]["size"]} bytes |
| Proposal | `{proposal["envelope"]["digest"]}`, attempt {payload["attempt"]} |
| Kind | {kind.replace("_", " ")} |
| Failed before, passed after | {len(tests)} |

{_bullets(tests)}

Old tests on the new code: {_code(old_tests)}

Existing tests that changed:

{_bullets(found)}

Not run, limitations and failures:

{_bullets(payload["limitations"])}

Remaining risks:

{_bullets(payload["residual_risks"])}

## What would invalidate this result

Another diff, another base commit, or a withdrawn permission, image, run or review.

Undo: apply the diff in reverse. The tree must then be `{payload["base_tree"]}`.

## Review

- [ ] Independent reviewer: not appointed

## Certification

- [ ] DCO: not signed. Only a person can do that
"""
    return {"title": title, "body": body}
