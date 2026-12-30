"""Ask one versioned question for one signed-in caller, and get a sealed, cited answer."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import (
    ContractError,
    Record,
    canonical,
    parse_time,
    reference,
    seal,
    sha256,
    validate,
    verify,
)
from retrieval import Access
from retrieval.service import EXPORTS

from .answers import ALWAYS, QUESTIONS, WITHOUT_SYMBOL, Abstain, Case, Found
from .citations import resolve
from .workspace import MAIN, Revision, View, Workspace

REQUEST = "engineering_query/request-1.0.0.json"
KIND = "engineering_query.answer"
NEEDS = {"reader": ("retrieval",), "local_model": EXPORTS["local_model"]}
"""Rights for each destination. Reading a file is not permission to put it before a model."""
INVALIDATED_BY = (
    "evidence_withdrawn",
    "expired",
    "grant_changed",
    "policy_epoch_advanced",
    "reference_moved",
    "revision_withdrawn",
    "source_withdrawn",
)
_ATTEMPTS = 3
_UNREADABLE = {"citation_mismatch", "missing_object", "object_mismatch"}


@dataclass
class Engine:
    workspace: Workspace
    actor: dict[str, str]

    def ask(self, access: Access, request: Any, now: str) -> Record:
        """``access`` is the authenticated session. Nothing in ``request`` can widen it."""
        return self._run(access, request, now)

    def _run(self, access: Access, request: Any, now: str, expected: Record | None = None) -> Record:
        request = checked(request)
        parse_time(now)
        # Naming somebody else must fail loudly. It is a mistake or an attempt.
        for field, held in (
            ("caller", access.principal), ("purpose", access.purpose), ("audience", access.audience),
        ):
            if request[field] != held:
                raise ContractError(f"{field}_mismatch")
        for _ in range(_ATTEMPTS):
            answer = self._attempt(access, request, now, expected)
            if answer is not None:
                return answer
        return self._result(access, request, now, "rights_changed", Found(), {}, {}, expected)

    def check(self, access: Access, request: Any, answer: Record, now: str, *, full: bool = False) -> None:
        """Raise ``stale_answer`` unless the same question still has exactly this answer.

        Asking again covers every reason at once: a moved branch, a withdrawn revision, a lost
        right, revoked evidence, and an answer somebody edited. Replay uses the same traversal,
        citations and live permissions as asking. It compares the rebuilt payload while rights
        are held. ``full`` also builds a new envelope, for callers checking the reference path.
        """
        verify(answer)
        if answer["envelope"]["kind"] != KIND:
            raise ContractError("wrong_kind")
        # Engines with a custom ask implementation keep their own replay semantics.
        if full or getattr(self.ask, "__func__", None) is not _ENGINE_ASK:
            if self.ask(access, request, now)["payload"] != answer["payload"]:
                raise ContractError("stale_answer")
        else:
            self._run(access, request, now, answer)

    def _attempt(
        self, access: Access, request: dict[str, Any], now: str, expected: Record | None,
    ) -> Record | None:
        """None if rights changed in between. Then everything starts over without the lost part."""
        needs = NEEDS[request["destination"]]
        workspace_revision = self.workspace.revision
        pinned: dict[tuple[str, str], Revision] = {}
        for row in request["repositories"]:
            for commit in filter(None, (row["commit"], row["base"])):
                revision = self.workspace.get(row["id"], commit)
                if revision is not None:
                    pinned[row["id"], commit] = revision
        identities = {i for revision in pinned.values() for i in revision.identities.values()}
        allowed: dict[str, dict[str, str]] = {}
        for operation in needs:
            allowed[operation] = access.permitted(operation, identities, now)
            identities = set(allowed[operation])
        views, source_of = {}, {}
        reason, found = "no_readable_answer", Found()
        try:
            for key, revision in pinned.items():
                paths = frozenset(p for p, i in revision.identities.items() if i in identities)
                if paths:
                    views[key] = self.workspace.view(revision, paths)
                    source_of[key] = revision.identities
            reason, found = self._answer(request, views, now, access)
        except ContractError as error:
            if error.code not in _UNREADABLE:
                raise
            reason, found = "citation_mismatch", Found()
        rows = found.finish()
        for item, view in rows:
            cited = item["citation"]
            item["source"] = source_of[cited["repository"], cited["commit"]][cited["path"]]
        used = {item["source"] for item, _ in rows}
        try:
            with access.hold(needs, used, now):
                if workspace_revision != self.workspace.revision:
                    return None
                verified_files: dict[tuple[str, str, str], list[str]] = {}
                try:
                    for item, view in rows:
                        resolve(view, item["citation"], verified_files=verified_files)
                except ContractError as error:
                    if error.code not in _UNREADABLE:
                        raise
                    reason, found, used = "citation_mismatch", Found(), set()
                if workspace_revision != self.workspace.revision:
                    return None
                if reason == "answered" and not rows:
                    reason = "no_evidence_found"
                return self._result(
                    access, request, now, reason, found, views,
                    {op: {i: d for i, d in row.items() if i in used} for op, row in allowed.items()},
                    expected,
                )
        except ContractError as error:
            if error.code != "context_not_permitted":
                raise
            return None

    def _answer(
        self, request: dict[str, Any], views: Mapping[tuple[str, str], View], now: str,
        access: Access,
    ) -> tuple[str, Found]:
        heads, bases = {}, {}
        for row in request["repositories"]:
            if view := views.get((row["id"], row["commit"])):
                heads[row["id"]] = view
            if row["base"] and (view := views.get((row["id"], row["base"]))):
                bases[row["id"]] = view
        if not heads and not bases:
            return "no_readable_answer", Found()
        case = Case(
            self.workspace, request["symbol"], heads, bases, now, access.engine.store.is_revoked
        )
        try:
            found = QUESTIONS[request["question"]](case)
        except Abstain as error:
            return error.reason, error.found or Found()
        # Finding nothing is not evidence that there is nothing.
        return ("answered" if found.items else "no_evidence_found"), found

    def _result(
        self, access: Access, request: dict[str, Any], now: str, reason: str, found: Found,
        views: Mapping[tuple[str, str], View], used: dict[str, dict[str, str]], expected: Record | None,
    ) -> Record:
        digest = sha256(canonical(request))
        items = [item for item, _ in found.items]
        payload = {
            "schema_version": "1.0.0",
            "request": digest,
            "question": request["question"],
            "caller": access.principal,
            "purpose": access.purpose,
            "audience": access.audience,
            "destination": request["destination"],
            "status": "answered" if reason == "answered" else "abstained",
            "symbol": found.symbol,
            "revisions": [
                {
                    "repository": name, "commit": commit, "tree": view.source.tree,
                    "current": self.workspace.refs.is_current(name, MAIN, commit),
                }
                for (name, commit), view in sorted(views.items())
            ],
            "items": items,
            "findings": found.rows(),
            "limitations": [*ALWAYS, *found.limitations],
            "treat_as": "data",
        }
        if expected is not None:
            if expected["payload"] != payload:
                raise ContractError("stale_answer")
            return expected
        needed = {decision for row in used.values() for decision in row.values()}
        return seal(
            kind=KIND,
            subject_id=f"engineering:answer:{digest[7:39]}",
            payload=payload,
            purpose="retrieval",
            actor=self.actor,
            policy_epoch=access.epoch,
            created_at=now,
            inputs=[
                reference("rights_decision", item) for item in access.decisions
                if item["envelope"]["digest"] in needed
            ],
            outcome="NOT_APPLICABLE" if reason == "answered" else "NO_DECISION",
            reasons=[reason],
            invalidated_by=INVALIDATED_BY,
        )


_ENGINE_ASK = Engine.ask


def checked(request: Any) -> dict[str, Any]:
    """A request of a known version, or ContractError. Checked again on every use."""
    if not isinstance(request, dict) or request.get("schema_version") != "1.0.0":
        raise ContractError("unsupported_version")
    validate(request, REQUEST)
    names = [row["id"] for row in request["repositories"]]
    if len(set(names)) != len(names):
        raise ContractError("duplicate_repository")
    if any(row["base"] == row["commit"] for row in request["repositories"]):
        raise ContractError("base_is_head")
    if request["symbol"] is None and request["question"] not in WITHOUT_SYMBOL:
        raise ContractError("symbol_required")
    return request
