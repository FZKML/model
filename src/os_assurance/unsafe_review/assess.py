"""What has been shown about the unsafe code in one exact change."""

import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Protocol

from fzkml_common import ContractError, Record, payload_digest, reference, seal, verify
from os_assurance import NOT_PUBLISHED, Acceptance, verdict

from .scan import activate, scan


class Reviewers(Protocol):
    """Boundary to reviewer identity and eligibility (#6, #24)."""

    def identity_verified(self, review: Record) -> bool:
        """The named person made this exact statement."""

    def qualified_independent(self, review: Record) -> bool:
        """That person is qualified for this scope and controls nothing the author controls."""


class NoReviewers:
    """The default until #6 publishes reviewer records: nobody is verified."""

    def identity_verified(self, review: Record) -> bool:
        return False

    def qualified_independent(self, review: Record) -> bool:
        return False


def _git(repository: str | Path, *arguments: str) -> bytes:
    done = subprocess.run(
        ["git", "-C", str(repository), *arguments], capture_output=True, check=False
    )
    if done.returncode:
        raise ContractError("source_unavailable")
    return done.stdout


def rust_files(repository: str | Path, commit: str) -> tuple[str, dict[str, tuple[str, bytes]]]:
    """The tree id and every Rust file at a commit, from Git objects. Nothing is checked out or run."""
    tree = _git(repository, "rev-parse", "--verify", f"{commit}^{{tree}}").decode().strip()
    files = {}
    for line in _git(repository, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if line.endswith(b".rs"):
            about, path = line.split(b"\t", 1)
            mode, _, blob = about.decode().split()
            if mode.startswith("100"):
                files[path.decode("utf-8", "replace")] = (
                    blob, _git(repository, "cat-file", "blob", blob))
    return tree, files


def inventory(
    *, repository: str, commit: str, tree: str, files: Mapping[str, tuple[str, bytes]],
    triple: str, cfg: Iterable[str], created_at: str,
) -> Record:
    """Index every site. A file that cannot be read is listed, never skipped silently."""
    cfg = sorted(set(cfg))
    sites, unreadable = [], []
    for path, (_, data) in sorted(files.items()):
        try:
            found = scan(path, data.decode("utf-8"))
            sites += [{**site, "active": activate(site, cfg)} for site in found]
        except (ContractError, UnicodeDecodeError, IndexError, KeyError):
            unreadable.append(path)
    return seal(
        kind="unsafe.inventory",
        subject_id=f"git:{repository}:{commit}:unsafe:{triple}",
        payload={
            "schema_version": "1.0.0", "repository": repository, "commit": commit, "tree": tree,
            "target": {"triple": triple, "cfg": cfg},
            "files": [{"path": path, "blob": blob} for path, (blob, _) in sorted(files.items())],
            "sites": sites, "unreadable": unreadable,
        },
        purpose="evidence", actor={"id": "tool:unsafe-index", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION",
        reasons=["inventory_only", *(["unreadable_files"] if unreadable else [])],
        invalidated_by=["scanner_changed", "source_commit_changed", "target_changed"],
    )


def _live(record: Record) -> set[str]:
    # A site that may be compiled counts as compiled.
    return {site["id"] for site in record["payload"]["sites"] if site["active"] != "NO"}


def change(base: Record, head: Record) -> dict[str, Any]:
    """The unsafe difference between two inventories of one repository and target."""
    old, new = base["payload"], head["payload"]
    if old["repository"] != new["repository"] or old["target"] != new["target"]:
        raise ContractError("target_mismatch")
    before, after = _live(base), _live(head)
    result = {
        "repository": new["repository"], "base": old["commit"], "head": new["commit"],
        "target": new["target"]["triple"],
        "added": sorted(after - before), "removed": sorted(before - after),
    }
    # The digest covers the cfg set too, so an approval cannot move to another configuration.
    result["change"] = payload_digest({**result, "cfg": new["target"]["cfg"]})
    return result


def _review(
    review: Record, diff: Mapping[str, Any], reviewers: Reviewers, maintainers: frozenset[str],
    authors: frozenset[str],
) -> tuple[bool, set[str]]:
    body = review["payload"]
    reasons = set()
    if body["head"] != diff["head"]:
        reasons.add("stale_head")
    if body["base"] != diff["base"]:
        reasons.add("stale_base")
    if body["target"] != diff["target"]:
        reasons.add("wrong_target")
    if body["change"] != diff["change"]:
        reasons.add("wrong_diff")
    if set(body["sites"]) - {*diff["added"], *diff["removed"]}:
        reasons.add("unknown_site")
    if body["verdict"] != "APPROVE":
        reasons.add("not_approved")
    # Who wrote the change comes from the caller. A reviewer does not get to say it.
    if body["author"] not in authors:
        reasons.add("author_mismatch")
    if review["envelope"]["actor"]["id"] != body["reviewer"]:
        reasons.add("statement_by_someone_else")
    if not reviewers.identity_verified(review):
        reasons.add("identity_unverified")
    if body["role"] == "independent":
        if body["reviewer"] in {body["author"], *authors}:
            reasons.add("reviewer_is_author")
        if body["qualification"] is None or not reviewers.qualified_independent(review):
            reasons.add("independence_unverified")
    else:
        # A platform approval can come from an agent that uses the maintainer's account.
        if body["identity"] != "ssh_signature":
            reasons.add("not_signed")
        if body["reviewer"] not in maintainers:
            reasons.add("not_a_listed_maintainer")
    return not reasons, reasons


def assess(
    base: Record,
    head: Record,
    *,
    created_at: str,
    authors: Iterable[str],
    reviews: Iterable[Record] = (),
    label: bool = False,
    trusted_workflow: Mapping[str, str] | None = None,
    maintainers: Iterable[str] = (),
    reviewers: Reviewers | None = None,
    acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """Keep the five facts apart. Only a qualified independent review of every site can lead to PASS.

    ``authors`` are everyone who wrote the change, from Git, not from a review.
    ``trusted_workflow`` is ``{"name", "head", "conclusion"}`` of the base-branch check.
    ``maintainers`` are the principals whose keys the base revision lists.
    """
    for record, kind in ((base, "unsafe.inventory"), (head, "unsafe.inventory")):
        verify(record)
        if record["envelope"]["kind"] != kind:
            raise ContractError("unknown_kind")
    diff = change(base, head)
    sites = {*diff["added"], *diff["removed"]}
    known = reviewers or NoReviewers()
    listed, wrote = frozenset(maintainers), frozenset(authors)
    if not wrote:
        raise ContractError("author_unknown")
    green = trusted_workflow or {}
    rows, covered, signed, rejected = [], set(), set(), False
    used = []
    for review in reviews:
        verify(review)
        if review["envelope"]["kind"] != "unsafe.review":
            raise ContractError("unknown_kind")
        used.append(review)
        body = review["payload"]
        counted, why = _review(review, diff, known, listed, wrote)
        if counted and body["role"] == "independent":
            covered |= set(body["sites"])
        elif counted:
            signed |= set(body["sites"])
        rejected |= body["verdict"] == "REJECT" and why <= {"not_approved"}
        rows.append({"reviewer": body["reviewer"], "role": body["role"], "counted": counted,
                     "reasons": sorted(why)})
    complete = not base["payload"]["unreadable"] and not head["payload"]["unreadable"]
    facts = {
        "inventory_complete": complete,
        "label": label,
        "maintainer_signature": bool(sites) and signed >= sites,
        "trusted_workflow": green.get("name") == "unsafe-review" and green.get("head") == diff["head"]
        and green.get("conclusion") == "success",
        "independent_review": bool(sites) and covered >= sites,
    }
    reasons = set()
    if not complete:
        reasons.add("inventory_incomplete")
    if not sites:
        reasons.add("no_unsafe_change")
    elif not facts["independent_review"]:
        reasons.add("independent_review_incomplete" if covered else "independent_review_missing")
    if facts["maintainer_signature"] and not facts["independent_review"]:
        reasons.add("maintainer_signature_is_not_independent")
    if facts["trusted_workflow"] and not facts["independent_review"]:
        reasons.add("green_workflow_is_not_review")
    if rejected:
        reasons.add("reviewer_rejected")
    draft: dict[str, Any] = {
        "schema_version": "1.0.0", **diff, "facts": facts,
        "reviews": sorted(rows, key=lambda row: (row["reviewer"], row["role"], row["reasons"])),
        "uncovered": sorted(sites - covered), "independent_acceptance": "NOT_OBTAINED",
    }
    # The acceptance has to be of the reviewed head inventory, which names the exact commit.
    accepted = verdict(head, acceptance)
    draft["independent_acceptance"] = accepted
    if accepted != "OBTAINED":
        reasons.add("independent_acceptance_missing")
    outcome = "FAIL" if rejected else "NO_DECISION" if reasons else "PASS"
    return seal(
        kind="unsafe.assessment",
        subject_id=f"git:{diff['repository']}:{diff['base']}..{diff['head']}:unsafe:{diff['target']}",
        payload=draft, purpose="evidence", actor={"id": "tool:unsafe-index", "role": "producer"},
        policy_epoch=0, created_at=created_at,
        inputs=[reference("base_inventory", base), reference("head_inventory", head),
                *(reference("review", review) for review in used)],
        outcome=outcome, reasons=reasons or {"independently_reviewed"},
        invalidated_by=["base_changed", "head_changed", "review_withdrawn", "target_changed"],
    )
