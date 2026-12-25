"""Scratch, candidate and admitted memory.

Two places, on purpose. Content lives in this store's own database, where it can be deleted. The
append-only ledger gets digests and lineage only. Withdrawals live in the governance store, so
neither an old copy of the content nor an old ledger can bring a withdrawn item back.
"""

import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fzkml_common import (
    ContractError,
    Record,
    canonical,
    parse_time,
    reference,
    seal,
    sha256,
    verify,
)
from policy import RightsEngine
from trust_boundary import Authority, Gate
from trust_boundary.gate import Decision as Crossing
from trust_boundary.review import verify_review

from .screen import screen

if TYPE_CHECKING:
    from .holders import Holder

ADMIT = "admit_memory"
CANDIDATE, DECISION = "admission.candidate", "admission.decision"
DERIVATION, WITHDRAWAL, PURGE = (
    "admission.derivation",
    "admission.withdrawal",
    "admission.purge",
)
STATE = "admission.repository_state"
OBSERVED_FOR = timedelta(days=1)
"""How long one look at a repository counts. After that its lessons wait for the next look."""
INVALIDATED_BY = (
    "claim_expired",
    "claim_superseded",
    "file_changed",
    "review_revoked",
    "rights_withdrawn",
    "source_withdrawn",
)
_SCHEMA = """
PRAGMA secure_delete = ON;
CREATE TABLE IF NOT EXISTS items (
  key TEXT PRIMARY KEY,
  state TEXT NOT NULL CHECK (state IN ('scratch', 'candidate', 'admitted', 'derived')),
  owner TEXT NOT NULL,
  sources TEXT NOT NULL,
  content BLOB NOT NULL
) STRICT;
"""


@dataclass(frozen=True)
class Change:
    repository: str
    before: str
    after: str
    files: tuple[tuple[str, str | None, str | None], ...]
    """(path, blob before, blob after). None where the file did not exist."""


@dataclass(frozen=True)
class Proposal:
    """What an author hands in. A summary of admitted items has parents and no change."""

    text: str
    domain: str
    sources: tuple[Record, ...]
    """Registered ``source.identity`` records the text rests on."""
    change: Change | None = None
    parents: tuple[str, ...] = ()


class Memory:
    def __init__(
        self,
        path: str | Path,
        engine: RightsEngine,
        gate: Gate,
        *,
        held_out: Collection[str],
        qualified_for: Callable[[str, str, list[str], str], bool] = lambda *_: False,
        actor: dict[str, str],
    ) -> None:
        """``qualified_for(reviewer, domain, authors, now)`` is the reviewer register (#6).

        By default nobody qualifies.
        """
        self.path = Path(path)
        self.engine, self.gate = engine, gate
        self.held_out, self.qualified_for, self.actor = frozenset(held_out), qualified_for, actor
        self.holders: list[Holder] = []
        self.watch: Callable[[str], None] = lambda step: None
        """Called between steps of a purge or restore. Tests use it to crash there."""
        # A restore that died half way leaves a copy that nobody checked. Never open it.
        self._pending.unlink(missing_ok=True)
        self.db = self._open(self.path)

    @property
    def _pending(self) -> Path:
        return self.path.with_name(self.path.name + ".restoring")

    @staticmethod
    def _open(path: Path) -> sqlite3.Connection:
        db = sqlite3.connect(path, isolation_level=None, timeout=10)
        db.executescript(_SCHEMA)
        return db

    @property
    def store(self) -> Any:
        return self.engine.store

    @property
    def ledger(self) -> Any:
        return self.engine.ledger

    @property
    def authority(self) -> Authority:
        return self.engine.authority

    def close(self) -> None:
        self.db.close()

    # Scratch: one worker's notes. Never searched, shared or promoted by itself.

    def note(self, owner: str, text: str, sources: Iterable[str] = ()) -> str:
        screen(text, self.held_out)
        key = f"memory:scratch:{sha256(canonical([owner, text]))[7:]}"
        self._put(key, "scratch", owner, sorted(set(sources)), text)
        return key

    def scratch(self, key: str, owner: str) -> str:
        row = self._row(key)
        if row is None or row["state"] != "scratch" or row["owner"] != owner or self.dead(key):
            raise ContractError("unknown_item")
        return str(row["content"].decode())

    # Candidate

    def propose(
        self,
        proposal: Proposal,
        *,
        author: str,
        decision: Record,
        claim: Record | None = None,
        regression: tuple[Record, Record] | None = None,
        now: str,
    ) -> Record:
        """Record a candidate. It can be reviewed, and read by nobody through ``read``.

        ``decision`` lets the author keep text that rests on every source (``storage``).
        """
        screen(proposal.text, self.held_out)
        self.authority.principal(author)
        if not proposal.sources and not proposal.parents:
            raise ContractError("source_missing")
        sources = []
        for item in proposal.sources:
            known = self.engine.registry.require(item["envelope"]["subject"]["id"])["payload"]
            if known["artifact"] is None:
                raise ContractError("source_missing")
            sources.append(
                {
                    "identity": item["envelope"]["subject"]["id"],
                    "revision": known["revision"],
                    "artifact_digest": known["artifact"]["digest"],
                }
            )
            if known["artifact"]["digest"] in self.held_out:
                raise ContractError("held_out_task")
        for parent in proposal.parents:
            if self._lineage(parent)["envelope"]["kind"] != DECISION or self.dead(parent):
                raise ContractError("parent_not_admitted")
        change, inputs = proposal.change, []
        if change is None:
            if not proposal.parents or claim is not None or regression is not None:
                raise ContractError("change_missing")
            tested = None
        else:
            if claim is None or regression is None:
                raise ContractError("evidence_missing")
            self._claim(claim, change, now)
            tested = _regression(regression, change)
            inputs = [
                reference("claim", claim),
                reference("regression_before", regression[0]),
                reference("regression_after", regression[1]),
            ]
        payload = {
            "schema_version": "1.0.0",
            "author": author,
            "domain": proposal.domain,
            "content_digest": sha256(proposal.text.encode()),
            "sources": sorted(sources, key=lambda item: item["identity"]),
            "parents": sorted(set(proposal.parents)),
            "change": None
            if change is None
            else {
                "repository": change.repository,
                "before": change.before,
                "after": change.after,
                "files": [
                    {"path": path, "before": old, "after": new}
                    for path, old, new in sorted(change.files)
                ],
            },
            "claim": claim["envelope"]["digest"] if claim else None,
            "regression": tested,
        }
        key = f"memory:item:{sha256(canonical(payload))[7:]}"
        needed = {item["identity"] for item in sources}
        for parent in payload["parents"]:
            needed |= self._sources(parent)
        with self._rights(needed, author, "storage", decision, now):
            return self._record_candidate(key, payload, proposal.text, inputs, now)

    def _record_candidate(
        self, key: str, payload: dict[str, Any], text: str, inputs: list[dict[str, str]], now: str
    ) -> Record:
        record = seal(
            kind=CANDIDATE,
            subject_id=key,
            payload=payload,
            purpose="evidence",
            actor=self.actor,
            policy_epoch=self.ledger.epoch,
            created_at=now,
            inputs=inputs,
            outcome="NO_DECISION",
            reasons=["review_missing"],
            invalidated_by=INVALIDATED_BY,
        )
        earlier: Record | None = self.ledger.head(CANDIDATE, key)
        if earlier is None:
            self.ledger.append(record)
        else:
            record = earlier
        if self.dead(key):
            raise ContractError("withdrawn")
        if self._row(key) is None:
            self._put(key, "candidate", payload["author"], [], text)
        return record

    def _claim(self, claim: Record, change: Change | None, now: str) -> None:
        """The claim graph accepted this claim, about the changed code, and still does."""
        verify(claim)
        envelope, payload = claim["envelope"], claim["payload"]
        if envelope["kind"] != "claim.decision" or envelope["decision"]["outcome"] != "PASS":
            raise ContractError("claim_not_accepted")
        head = self.ledger.head("claim.decision", envelope["subject"]["id"])
        if head is None or head["envelope"]["digest"] != envelope["digest"]:
            raise ContractError("claim_superseded")
        if payload["expires_at"] is not None and now >= payload["expires_at"]:
            raise ContractError("claim_expired")
        if change is not None and payload["scope"]["revision"] != change.after:
            raise ContractError("claim_about_other_revision")

    # The code a lesson is about

    def observe(
        self, repository: str, commit: str, blob_at: Callable[[str], str | None], now: str
    ) -> Record:
        """Record what the followed branch holds now, for every file a lesson names.

        ``blob_at`` gives the blob id of a path at ``commit``, or None. The caller vouches that
        this commit is the head of the branch.
        """
        parse_time(now)
        with self.store.transaction():
            earlier = self.ledger.head(STATE, repository)
            if earlier is not None and now < earlier["envelope"]["created_at"]:
                raise ContractError("observation_out_of_order")
            changes = [item["payload"]["change"] for item in self.ledger.history(CANDIDATE)]
            paths = {
                file["path"]
                for change in changes
                if change and change["repository"] == repository
                for file in change["files"]
            }
            record = seal(
                kind=STATE,
                subject_id=repository,
                payload={
                    "schema_version": "1.0.0",
                    "repository": repository,
                    "commit": commit,
                    "files": [{"path": path, "blob": blob_at(path)} for path in sorted(paths)],
                },
                purpose="evidence",
                actor=self.actor,
                policy_epoch=self.ledger.epoch,
                created_at=now,
                invalidated_by=["branch_moved", "observation_expired"],
                previous=earlier,
            )
            self.ledger.append(record)
        return record

    def outdated(self, key: str, now: str) -> list[str]:
        """Why the code no longer matches this item or anything above it. Empty if it does.

        The item is kept, since the branch may return to that code. Until then nobody reads it.
        """
        found = set()
        for record in self._ancestry(key):
            candidate = record["payload"].get("candidate")
            body = (self.ledger.get(candidate) if candidate else record)["payload"]
            if body.get("change"):
                found |= self._difference(body["change"], now)
        return sorted(found)

    def _difference(self, change: dict[str, Any], now: str) -> set[str]:
        state = self.ledger.head(STATE, change["repository"])
        if state is None:
            return {"repository_not_observed"}
        age = parse_time(now) - parse_time(state["envelope"]["created_at"])
        if not timedelta(0) <= age < OBSERVED_FOR:
            return {"repository_state_stale"}
        held = {item["path"]: item["blob"] for item in state["payload"]["files"]}
        found = set()
        for file in change["files"]:
            if file["path"] not in held:
                found.add("repository_not_observed")
            elif held[file["path"]] != file["after"]:
                # Before the change again: it was never merged, or it was reverted.
                undone = held[file["path"]] == file["before"]
                found.add("change_not_in_place" if undone else "file_changed")
        return found

    # Admission

    def admit(
        self,
        candidate: Record,
        *,
        review: Any,
        request: Any,
        capability: Any,
        decision: Record,
        now: str,
    ) -> Record:
        """Promote one candidate. Every condition must hold at the same moment.

        ``decision`` is a rights decision for ``storage`` that covers every source. ``request``
        and ``capability`` are the gate statements for crossing edge e07.
        """
        parse_time(now)
        verify(candidate)
        key = candidate["envelope"]["subject"]["id"]
        holder = decision["payload"]["principal"]
        # The gate must not run inside another transaction, so everything is checked twice: before
        # the capability is spent, and again in the transaction that admits. If something changed in
        # between, the capability is lost and nothing is admitted.
        with self.store.transaction():
            self._reviewer(candidate, review, request, now)
            with self._rights(self._sources(key), holder, "storage", decision, now):
                pass
        crossing = self.gate.check(request, capability, review=review, now=now)
        if not crossing.allowed:
            raise ContractError("admission_denied", crossing.reason)
        self.watch("crossed")
        with self.store.transaction():
            reviewer = self._reviewer(candidate, review, request, now)
            with self._rights(self._sources(key), holder, "storage", decision, now):
                record = self._decision(candidate, reviewer, review, decision, crossing, now)
                self.ledger.append(record)
        # A label only. Whether an item is admitted is read from the ledger.
        self.db.execute("UPDATE items SET state = 'admitted' WHERE key = ?", (key,))
        return record

    def _reviewer(self, candidate: Record, review: Any, request: Any, now: str) -> str:
        """Everything admission needs except rights and the gate. Returns the reviewer."""
        key, payload = candidate["envelope"]["subject"]["id"], candidate["payload"]
        row = self._row(key)
        if self.ledger.head(CANDIDATE, key) != candidate or row is None:
            raise ContractError("unknown_candidate")
        if self._admitted(key):
            raise ContractError("already_admitted")
        if sha256(row["content"]) != payload["content_digest"]:
            raise ContractError("content_mismatch")
        screen(row["content"].decode(), self.held_out)
        if self.dead(key):
            raise ContractError("withdrawn")
        if payload["claim"]:
            self._claim(self.ledger.get(payload["claim"]), None, now)
        for reason in self.outdated(key, now):
            raise ContractError(reason)
        resource = {"id": key, "digest": candidate["envelope"]["digest"]}
        # The gate keeps the reviewer apart from the issuer and the worker. The author is known
        # only here.
        reviewer = verify_review(
            self.authority,
            review,
            action=ADMIT,
            resource=resource,
            apart_from=(self.authority.principal(payload["author"]),),
            now=now,
        )
        if not self.qualified_for(reviewer.id, payload["domain"], [payload["author"]], now):
            raise ContractError("reviewer_not_qualified")
        wanted = request["record"]["payload"]
        if (wanted["action"], wanted["resource"]) != (ADMIT, resource):
            raise ContractError("request_mismatch")
        return reviewer.id

    def _decision(
        self,
        candidate: Record,
        reviewer: str,
        review: Any,
        rights: Record,
        crossing: Crossing,
        now: str,
    ) -> Record:
        payload = candidate["payload"]
        return seal(
            kind=DECISION,
            subject_id=candidate["envelope"]["subject"]["id"],
            payload={
                "schema_version": "1.0.0",
                "candidate": candidate["envelope"]["digest"],
                "content_digest": payload["content_digest"],
                "author": payload["author"],
                "sources": payload["sources"],
                "parents": payload["parents"],
                "claim": payload["claim"],
                "reviewer": reviewer,
                "review": review["record"]["envelope"]["digest"],
                "rights": rights["envelope"]["digest"],
            },
            purpose="governance",
            actor=self.actor,
            policy_epoch=self.ledger.epoch,
            created_at=now,
            inputs=[
                reference("candidate", candidate),
                reference("review", review["record"]),
                reference("rights_decision", rights),
                reference("gate", crossing.receipt),
            ],
            outcome="ALLOW",
            reasons=["independently_verified"],
            invalidated_by=INVALIDATED_BY,
        )

    def derive(self, kind: str, parents: Iterable[str], content: bytes, now: str) -> str:
        """Register an embedding, cache entry or replica of standing items.

        These are mechanical copies. A summary says something new, so it goes through ``propose``.
        """
        held = sorted(set(parents))
        with self.store.transaction():
            if not held or any(self.dead(parent) or not self._admitted(parent) for parent in held):
                raise ContractError("parent_not_admitted")
            payload = {
                "schema_version": "1.0.0",
                "kind": kind,
                "parents": held,
                "sources": [],
                "content_digest": sha256(content),
            }
            key = f"memory:derived:{sha256(canonical(payload))[7:]}"
            if self.ledger.head(DERIVATION, key) is None:
                self.ledger.append(
                    seal(
                        kind=DERIVATION,
                        subject_id=key,
                        payload=payload,
                        purpose="evidence",
                        actor=self.actor,
                        policy_epoch=self.ledger.epoch,
                        created_at=now,
                        invalidated_by=INVALIDATED_BY,
                    )
                )
        self._put(key, "derived", self.actor["id"], [], content)
        return key

    # Reading

    def read(self, key: str, *, principal: str, decision: Record, now: str) -> bytes:
        with self.using(key, principal=principal, decision=decision, now=now):
            row = self._row(key)
            if row is None:
                raise ContractError("unknown_item")
            if sha256(row["content"]) != self._lineage(key)["payload"]["content_digest"]:
                raise ContractError("content_mismatch")
            return bytes(row["content"])

    @contextmanager
    def using(self, key: str, *, principal: str, decision: Record, now: str) -> Iterator[None]:
        """Hold an item's standing and the reader's rights steady while the body runs."""
        parse_time(now)
        with self.store.transaction():
            if not self._admitted(key):
                raise ContractError("not_admitted")
            if self.dead(key):
                raise ContractError("withdrawn")
            for record in self._ancestry(key):
                claim = record["payload"].get("claim")
                if claim:
                    self._claim(self.ledger.get(claim), None, now)
            for reason in self.outdated(key, now):
                raise ContractError(reason)
            with self._rights(self._sources(key), principal, "retrieval", decision, now):
                yield

    @contextmanager
    def _rights(
        self, needed: set[str], principal: str, operation: str, decision: Record, now: str
    ) -> Iterator[None]:
        """One decision must cover every source above the item. Memory adds no rights."""
        covered = {source["identity"] for source in decision["payload"]["sources"]}
        if not needed or not needed <= covered:
            raise ContractError("source_not_covered")
        with self.engine.using(
            decision, principal=principal, operation=operation, identity=min(needed), now=now
        ):
            yield

    # Lineage, read from the ledger so that an edited database cannot shorten it

    def _lineage(self, key: str) -> Record:
        for kind in (DECISION, DERIVATION, CANDIDATE):
            record: Record | None = self.ledger.head(kind, key)
            if record is not None:
                return record
        raise ContractError("unknown_item")

    def _admitted(self, key: str) -> bool:
        try:
            return self._lineage(key)["envelope"]["kind"] in (DECISION, DERIVATION)
        except ContractError:
            return False

    def _ancestry(self, key: str) -> list[Record]:
        found: dict[str, Record] = {}
        todo = [key]
        while todo:
            current = todo.pop()
            if current not in found:
                found[current] = self._lineage(current)
                todo += found[current]["payload"]["parents"]
        return list(found.values())

    def _sources(self, key: str) -> set[str]:
        return {
            source["identity"]
            for record in self._ancestry(key)
            for source in record["payload"]["sources"]
        }

    def dead(self, ref: str) -> bool:
        """Is this item or source gone? Anything unknown counts as gone."""
        if ref.startswith("source:"):
            return bool(self.store.is_revoked(ref)) or self._permit_withdrawn(ref)
        if ref.startswith("memory:scratch:"):
            row = self._row(ref)
            return row is None or any(self.dead(item) for item in json.loads(row["sources"]))
        try:
            records = self._ancestry(ref)
        except ContractError:
            return True
        for record in records:
            payload, envelope = record["payload"], record["envelope"]
            named = [envelope["subject"]["id"], envelope["digest"]] + [
                payload.get(field)
                for field in ("candidate", "claim", "review", "reviewer", "author")
            ]
            # The test receipts are named only by the candidate behind a decision.
            candidate = payload.get("candidate") and self.ledger.get(payload["candidate"])
            for item in (record, *([candidate] if candidate else [])):
                named += [one["digest"] for one in item["envelope"]["inputs"]]
            if any(item and self.store.is_revoked(item) for item in named):
                return True
            if payload.get("claim") and self._claim_undone(payload["claim"]):
                return True
            if any(self.dead(source["identity"]) for source in payload["sources"]):
                return True
        return False

    def _claim_undone(self, digest: str) -> bool:
        """Was anything the accepted claim rests on withdrawn: a run, its author, a review?"""
        claim = self.ledger.get(digest)
        if claim is None:
            return True
        body = claim["payload"]
        behind = [body["basis"], *body["evidence"], *body["people"]]
        behind += [item["digest"] for item in claim["envelope"]["inputs"]]
        return any(self.store.is_revoked(item) for item in behind)

    def _permit_withdrawn(self, identity: str) -> bool:
        """The rights engine refuses these too. Checked here so that copies are deleted."""
        records = self.engine.registry.ledger  # Where the engine keeps its grants.
        subjects = {
            record["envelope"]["subject"]["id"]
            for record in records.find("rights.grant", "identity", identity)
        }
        heads = [records.head("rights.grant", subject)["payload"] for subject in subjects]
        return any(head["effect"] == "permit" and head["status"] == "withdrawn" for head in heads)

    # Removal

    def withdraw(self, statement: Any, now: str) -> int:
        """Deny at once, then raise the epoch. Deleting copies comes after and may take time.

        The target is a source, an item, a claim, a review or a person. There is no undo.
        """
        self.authority.verify(statement, kind=WITHDRAWAL, role="policy_owner", now=now)
        record = statement["record"]
        self.store.revoke(record["payload"]["target"])
        self.watch("revoked")
        epoch: int = self.store.advance_epoch(self.ledger, "memory_withdrawal")
        return epoch

    def purge(self, now: str) -> Record:
        """Delete every copy that no longer stands. Safe to repeat after a crash."""
        self._retire()
        removed = self._sweep(self.db)
        places = []
        for holder in self.holders:
            self.watch("holder")
            try:
                count = holder.purge(self.dead)
                left = holder.residual(self.dead)
                state = "clean" if left == 0 else "copies_remain"
            except ConnectionError:
                count, left, state = 0, None, "unreachable"
            places.append(
                {
                    "name": holder.name,
                    "state": state,
                    "removed": count,
                    "residual": left,
                }
            )
        left = sum(self.dead(key) for key in self._keys(self.db))
        complete = left == 0 and all(place["state"] == "clean" for place in places)
        with self.store.transaction():
            self.store.synchronize(self.ledger, "memory_withdrawal")
            record = seal(
                kind=PURGE,
                subject_id=f"admission:purge:{self.ledger.count(PURGE) + 1}",
                payload={
                    "schema_version": "1.0.0",
                    "removed": removed,
                    "residual": left,
                    "holders": sorted(places, key=lambda place: str(place["name"])),
                    "complete": complete,
                },
                purpose="incident_response",
                actor=self.actor,
                policy_epoch=self.ledger.epoch,
                created_at=now,
                outcome="PASS" if complete else "NO_DECISION",
                reasons=["purge_complete" if complete else "copies_unconfirmed"],
                invalidated_by=["source_withdrawn", "store_restored"],
            )
            self.ledger.append(record)
        return record

    def _retire(self) -> None:
        """Withdraw for good what rests on a replaced claim.

        Reading it is refused already, but only the ledger says so. An older copy of the ledger
        would bring it back, and a tombstone in the governance store does not go back.
        """
        replaced = []
        for key in self._keys(self.db):
            if key.startswith("memory:scratch:") or self.dead(key):
                continue
            claim = self._lineage(key)["payload"].get("claim")
            known = self.ledger.get(claim) if claim else None
            if known is not None:
                head = self.ledger.head("claim.decision", known["envelope"]["subject"]["id"])
                if head["envelope"]["digest"] != claim:
                    replaced.append(key)
        if replaced:  # First, so that a crash below leaves it to the next purge to raise again.
            self.store.advance_epoch(self.ledger, "memory_claim_replaced")
        for key in replaced:
            self.store.revoke(key)
            self.watch("retired")

    def _sweep(self, db: sqlite3.Connection) -> list[str]:
        gone = [key for key in self._keys(db) if self._gone(db, key)]
        for key in gone:
            self.watch("delete")
            db.execute("DELETE FROM items WHERE key = ?", (key,))
        if gone:
            db.execute("VACUUM")
        return gone

    def _gone(self, db: sqlite3.Connection, key: str) -> bool:
        if not key.startswith("memory:scratch:"):
            return self.dead(key)
        row = db.execute("SELECT sources FROM items WHERE key = ?", (key,)).fetchone()
        return any(self.dead(item) for item in json.loads(row[0]))

    def backup(self, target: str | Path) -> None:
        """The name appears only once the copy is whole."""
        part = Path(target).with_name(Path(target).name + ".part")
        part.unlink(missing_ok=True)
        copy = sqlite3.connect(part)
        try:
            self.db.backup(copy)
            self.watch("copied")
        finally:
            copy.close()
        os.replace(part, target)

    def restore(self, backup: str | Path) -> list[str]:
        """Replay every withdrawal on the copy before anyone can read from it."""
        shutil.copyfile(backup, self._pending)
        _whole(self._pending)
        copy = self._open(self._pending)
        try:
            self.watch("restoring")
            removed = self._sweep(copy)
        finally:
            copy.close()
        self.db.close()
        os.replace(self._pending, self.path)
        self.db = self._open(self.path)
        return removed

    # Rows

    @staticmethod
    def _keys(db: sqlite3.Connection) -> list[str]:
        return [row[0] for row in db.execute("SELECT key FROM items ORDER BY key")]

    def _row(self, key: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT state, owner, sources, content FROM items WHERE key = ?", (key,)
        ).fetchone()
        return (
            dict(zip(("state", "owner", "sources", "content"), row, strict=True)) if row else None
        )

    def _put(
        self, key: str, state: str, owner: str, sources: list[str], content: str | bytes
    ) -> None:
        body = content.encode() if isinstance(content, str) else content
        self.db.execute(
            "INSERT OR IGNORE INTO items VALUES (?, ?, ?, ?, ?)",
            (key, state, owner, json.dumps(sources), body),
        )


def _whole(path: Path) -> None:
    """Refuse a cut or foreign file. SQLite would open an empty one as an empty memory."""
    db = sqlite3.connect(path)
    try:
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        sound = "items" in names and db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    except sqlite3.DatabaseError:
        sound = False
    finally:
        db.close()
    if not sound:
        path.unlink()
        raise ContractError("backup_damaged")


def _regression(receipts: tuple[Record, Record], change: Change) -> dict[str, str]:
    """The same command failed on the old commit and passed on the new one."""
    before, after = (verify(item) for item in receipts)
    for item, commit in ((before, change.before), (after, change.after)):
        payload = item["payload"]
        if item["envelope"]["kind"] != "common.receipt" or payload["source_commit"] != commit:
            raise ContractError("regression_mismatch")
        if not payload["source_clean"]:
            raise ContractError("regression_on_edited_tree")
    failed = {
        check["command"]
        for check in before["payload"]["checks"]
        if check["observed_exit"] != check["expected_exit"]
    }
    passed = {
        check["command"]
        for check in after["payload"]["checks"]
        if check["observed_exit"] == check["expected_exit"] and check["tests_run"] > 0
    }
    if not failed & passed:
        raise ContractError("regression_not_shown")
    return {
        "command": min(failed & passed),
        "before": before["envelope"]["digest"],
        "after": after["envelope"]["digest"],
    }
