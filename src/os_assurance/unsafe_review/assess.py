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


class Tree:
    """The files of one commit, read from Git objects. Links and submodules are named, never followed."""

    def __init__(self, repository: str | Path, commit: str) -> None:
        self.repository = repository
        self.id = _git(repository, "rev-parse", "--verify", f"{commit}^{{tree}}").decode().strip()
        self.blobs: dict[str, str] = {}
        self.other: list[str] = []
        for line in _git(repository, "ls-tree", "-r", "-z", commit).split(b"\0"):
            if line:
                about, path = line.split(b"\t", 1)
                mode, _, blob = about.decode().split()
                name = path.decode("utf-8", "replace")
                if mode.startswith("100"):
                    self.blobs[name] = blob
                else:
                    self.other.append(name)

    def read(self, path: str) -> bytes | None:
        return _git(self.repository, "cat-file", "blob", self.blobs[path]) if path in self.blobs else None

    def files(self) -> dict[str, tuple[str, bytes]]:
        return {path: (blob, _git(self.repository, "cat-file", "blob", blob))
                for path, blob in self.blobs.items()}


def rust_files(repository: str | Path, commit: str) -> tuple[str, dict[str, tuple[str, bytes]]]:
    """The tree id and every Rust file at a commit, from Git objects. Nothing is checked out or run."""
    tree = Tree(repository, commit)
    return tree.id, {path: (blob, tree.read(path) or b"") for path, blob in tree.blobs.items()
                     if path.endswith(".rs")}


def inventory(
    *, repository: str, commit: str, tree: str, files: Mapping[str, tuple[str, bytes]],
    triple: str, cfg: Iterable[str], created_at: str,
) -> Record:
    """Index every site. A file that cannot be read is listed, never skipped silently.

    ``files`` may hold more than Rust. A file that a site pastes in has to be there, since its bytes
    are part of that site. It is then listed too. Files that no site uses are left out.
    """
    cfg = sorted(set(cfg))
    sites, unreadable = [], []
    listed = {path for path in files if path.endswith(".rs")}

    def read(path: str) -> bytes | None:
        if path not in files:
            return None
        listed.add(path)
        return files[path][1]

    for path in sorted(listed):
        data = files[path][1]
        try:
            found = scan(path, data.decode("utf-8"), read)
            sites += [{**site, "active": activate(site, cfg)} for site in found]
        except (ContractError, UnicodeDecodeError, IndexError, KeyError):
            unreadable.append(path)
    return seal(
        kind="unsafe.inventory",
        subject_id=f"git:{repository}:{commit}:unsafe:{triple}",
        payload={
            "schema_version": "1.0.0", "repository": repository, "commit": commit, "tree": tree,
            "target": {"triple": triple, "cfg": cfg},
            "files": [{"path": path, "blob": blob} for path, (blob, _) in sorted(files.items())
                      if path in listed],
            "sites": sites, "unreadable": unreadable,
        },
        purpose="evidence", actor={"id": "tool:unsafe-index", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION",
        reasons=["inventory_only", *(["unreadable_files"] if unreadable else [])],
        invalidated_by=["scanner_changed", "source_commit_changed", "target_changed"],
    )


def belongs(context: Record, index: Record) -> None:
    """Refuse a context that does not describe the build of this inventory."""
    verify(context)
    if context["envelope"]["kind"] != "unsafe.context":
        raise ContractError("unknown_kind")
    build, inventory = context["payload"], index["payload"]
    if (build["inventory"] != index["envelope"]["digest"]
            or any(build[field] != inventory[field] for field in ("repository", "commit", "tree"))
            or build["build"]["triple"] != inventory["target"]["triple"]):
        raise ContractError("context_mismatch")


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
    authors: frozenset[str], context: Record | None,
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
        # A review from before contexts (1.0.0) does not say what was built, or what it looked at.
        if "context" not in body:
            reasons.add("scope_not_named")
        elif context is None or body["context"] != context["envelope"]["digest"]:
            reasons.add("wrong_configuration")
        elif context["payload"]["unresolved"] and body["verdict"] == "APPROVE":
            reasons.add("context_incomplete")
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
    context: Record | None = None,
    maintainers: Iterable[str] = (),
    reviewers: Reviewers | None = None,
    acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """Keep the five facts apart. Only a qualified independent review of every site can lead to PASS.

    ``authors`` are everyone who wrote the change, from Git, not from a review.
    ``trusted_workflow`` is ``{"name", "head", "conclusion"}`` of the base-branch check.
    ``maintainers`` are the principals whose keys the base revision lists.
    ``context`` is the build that ``head`` belongs to. An independent review has to name it.
    """
    for record, kind in ((base, "unsafe.inventory"), (head, "unsafe.inventory")):
        verify(record)
        if record["envelope"]["kind"] != kind:
            raise ContractError("unknown_kind")
    diff = change(base, head)
    if context is not None:
        belongs(context, head)
    sites = {*diff["added"], *diff["removed"]}
    asked = {site["id"]: set(site["obligations"]) for item in (base, head) for site in item["payload"]["sites"]}
    settled: dict[str, set[str]] = {}
    known = reviewers or NoReviewers()
    listed, wrote = frozenset(maintainers), frozenset(authors)
    if not wrote:
        raise ContractError("author_unknown")
    green = trusted_workflow or {}
    rows, signed, rejected = [], set(), False
    used = []
    for review in reviews:
        verify(review)
        if review["envelope"]["kind"] != "unsafe.review":
            raise ContractError("unknown_kind")
        used.append(review)
        body = review["payload"]
        counted, why = _review(review, diff, known, listed, wrote, context)
        if counted and body["role"] == "independent":
            for site in body["sites"]:
                settled.setdefault(site, set()).update(body["scope"]["obligations"])
        elif counted:
            signed |= set(body["sites"])
        # Someone who refuses need not have named the build they looked at.
        rejected |= body["verdict"] == "REJECT" and why <= {
            "not_approved", "scope_not_named", "wrong_configuration"}
        rows.append({"reviewer": body["reviewer"], "role": body["role"], "counted": counted,
                     "reasons": sorted(why)})
    # A site is covered once every question it raises was in the scope of a review that counts.
    covered = {site for site, answers in settled.items() if asked[site] <= answers}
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
    if context is not None and context["payload"]["unresolved"]:
        reasons.add("context_incomplete")
    if not sites:
        reasons.add("no_unsafe_change")
    elif not facts["independent_review"]:
        reasons.add("independent_review_incomplete" if settled else "independent_review_missing")
    if settled.keys() - covered:
        reasons.add("review_scope_partial")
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
                *([reference("context", context)] if context else []),
                *(reference("review", review) for review in used)],
        outcome=outcome, reasons=reasons or {"independently_reviewed"},
        invalidated_by=["base_changed", "configuration_changed", "head_changed", "review_withdrawn",
                        "target_changed"],
    )
