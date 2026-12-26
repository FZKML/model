"""What exactly a run tested: repository, base, head, patch and test scope."""

import re
from pathlib import Path
from typing import Any, NamedTuple

from fzkml_common import ContractError, payload_digest
from patches.git import git

_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


class Patch(NamedTuple):
    """One change to one repository. ``digest`` covers every changed path, mode and blob."""

    repository: str  # GitHub's owner/name
    base: str
    head: str
    digest: str

    def checked(self) -> "Patch":
        if not (_COMMIT.match(self.base) and _COMMIT.match(self.head) and _DIGEST.match(self.digest)):
            # A branch, a tag or a short id can name something else tomorrow.
            raise ContractError("moving_reference")
        return self

    def of(self, repository: str, base: str, head: str) -> bool:
        return (self.repository.lower(), self.base, self.head) == (repository.lower(), base, head)


def patch(checkout: str | Path, repository: str, base: str, head: str) -> Patch:
    """The patch between two commits, read from Git objects.

    Like a pull request, it starts at the merge base. The digest is over tree
    entries, not over diff text, whose form depends on the Git version and its
    settings. ``repository`` is the caller's word: a checkout does not prove its name.
    """
    Patch(repository, base, head, "sha256:" + "0" * 64).checked()
    folder = Path(checkout)
    if git(folder, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ContractError("history_incomplete")  # The merge base could be the wrong one.
    for commit in (base, head):
        if git(folder, "cat-file", "-t", commit).strip() != b"commit":
            raise ContractError("not_a_commit")
    start = git(folder, "merge-base", "--all", base, head).decode("ascii").split()
    if len(start) != 1:
        raise ContractError("ambiguous_merge_base")
    raw = git(folder, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-abbrev", start[0], head)
    fields = raw.split(b"\0")[:-1]
    try:
        # ":<old mode> <new mode> <old blob> <new blob> <status>", then the path.
        entries = [[*about.decode("ascii").lstrip(":").split(" "), path.decode("utf-8")]
                   for about, path in zip(fields[::2], fields[1::2], strict=True)]
    except UnicodeDecodeError:
        raise ContractError("path_not_utf8") from None
    return Patch(repository, base, head, payload_digest({"format": "tree-entries-1", "entries": entries}))


def scope(receipt: dict[str, Any]) -> str:
    """Digest of what ran for a receipt's payload: event, workflow bytes and the jobs not skipped."""
    workflow = receipt["workflow"]
    return payload_digest({
        "event": receipt["run"]["event"],
        "workflow": {key: workflow[key] for key in ("path", "blob", "called")},
        "jobs": sorted(job["name"] for job in receipt["jobs"] if job["conclusion"] != "skipped"),
    })
