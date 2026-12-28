"""A synthetic repair on its way to becoming memory."""

from pathlib import Path
from typing import Any

import claim_support as claims
from reviewer_support import ReviewWorld
from rights_support import RightsWorld
from support import ACTOR, digest
from trust_support import LATER, PRINCIPALS, T0, T1, T2

from claim_graph import Graph, accept, assess, edge
from fzkml_common import Record, seal
from memory import ADMIT, Change, Memory, Proposal
from trust_boundary import Principal

BEFORE, AFTER = "a" * 40, "b" * 40
AUTHOR, KEEPER, READER = "worker:author", "worker:keeper", "worker:reader"
SECOND = "worker:second"
LESSON = "Use the zebrafinch guard before adding: an unchecked sum wrapped to zero."
CHANGE = Change("example.invalid/synthetic/core", BEFORE, AFTER, (("src/sum.rs", "c" * 40, "d" * 40),))
HELD_OUT = {digest("9")}


def receipt(commit: str, code: int, **changes: Any) -> Record:
    payload = {
        "schema_version": "1.0.0", "source_commit": commit, "source_tree": "e" * 40, "source_clean": True,
        "environment": {"python": "3.13", "sqlite": "3", "jsonschema": "4", "platform": "linux"},
        "checks": [{"command": "run sum tests", "expected_exit": 0, "observed_exit": code, "tests_run": 3,
                    "tests_skipped": 0, "output_digest": digest("7")}],
        "not_run": [], "limitations": ["Synthetic."], "independent_acceptance": "NOT_OBTAINED",
    }
    return seal(
        kind="common.receipt", subject_id=f"synthetic:receipt:{commit[:4]}", payload={**payload, **changes},
        purpose="evidence", actor=ACTOR, policy_epoch=0, created_at=T0,
    )


ROLES = frozenset({"capability_holder", "rights_requester"})
PEOPLE = {
    "keeper": Principal(KEEPER, "retrieval", ROLES, "org-k", LATER),
    # Shares a controller with the reviewer called same_author.
    "author": Principal(AUTHOR, "execution", ROLES, "org-w", LATER),
    # Shares a controller with the reviewer called reviewer, and with the one called colleague.
    "second": Principal(SECOND, "execution", ROLES, "org-c", LATER),
}


class Library(RightsWorld):
    """Files on disk, so that restarts and restores are real."""

    def __init__(self, folder: str) -> None:
        self.folder = Path(folder)
        self.conflicts: set[str] = set()
        super().__init__(str(self.folder / "governance.db"), str(self.folder / "ledger.db"))
        for name, principal in PEOPLE.items():
            self.authority.enroll(principal, name, name.encode().ljust(32, b"-"), LATER)
        self.memory = self.open()
        self.blobs: dict[str, str | None] = {"src/sum.rs": "d" * 40}

    def look(self, now: str = T0, **blobs: str | None) -> Record:
        """What the synthetic branch holds. By default the change is in place."""
        return self.memory.observe(CHANGE.repository, "f" * 40, {**self.blobs, **blobs}.get, now)

    def open(self, **changes: Any) -> Memory:
        options: dict[str, Any] = {
            "held_out": HELD_OUT, "actor": {"id": KEEPER, "role": "memory_keeper"},
            # Test double for the reviewer register (#6).
            "qualified_for": lambda reviewer, domain, authors, now: (
                (reviewer, domain) == ("reviewer:one", "arithmetic") and now < T2
                and bool(authors) and not self.conflicts & set(authors)
            ),
        }
        return Memory(self.folder / "memory.db", self.engine, self.gate, **{**options, **changes})

    def close(self) -> None:
        self.memory.close()
        super().close()

    def signed_by(self, who: str, kind: str, role: str, payload: dict[str, Any], subject: str) -> Any:
        ids = {name: person.id for name, person in {**PRINCIPALS, **PEOPLE}.items()}
        return self.authority.sign(who, seal(
            kind=kind, subject_id=subject, payload={"schema_version": "1.0.0", **payload},
            purpose="governance", actor={"id": ids[who], "role": role}, policy_epoch=self.store.epoch,
            created_at=T0,
        ))

    # Rights

    def permitted(self, name: str, **changes: Any) -> Record:
        source = self.source(name.encode(), name=name)
        self.grants = getattr(self, "grants", {})
        self.grants[name] = self.grant(source, name, **{
            "operations": ["retrieval", "storage"], "principals": [AUTHOR, SECOND, KEEPER, READER], **changes,
        })
        return source

    def rights(self, operation: str, who: str, *sources: Record, now: str = T1) -> Record:
        statement = self.ask(*sources, operation=operation)
        if who != "reader":
            body = {k: v for k, v in statement["record"]["payload"].items() if k != "schema_version"}
            statement = self.signed_by(who, "rights.request", "rights_requester", body, "synthetic:request")
        return self.engine.decide(statement, now)

    # Evidence

    def claim(self, revision: str = AFTER, reviewed: bool = True, name: str = "claim",
              previous: Record | None = None, **more: Any) -> Record:
        """An accepted claim about the repaired revision, recorded in the ledger."""
        about = {**claims.about(), "revision": revision}
        top, seen = claims.claim(name, about), claims.run(of=about, **more)
        graph = Graph([top, seen], [edge("supports", seen, top)])
        found = assess(graph, top["id"], T1)
        reviews = [claims.review(self, found)] if reviewed else []
        record = accept(graph, top["id"], reviews=reviews, authority=self.authority, now=T1,
                        record=claims.sealed(graph, self.store.epoch), actor=ACTOR, previous=previous)
        self.ledger.append(record)
        return record

    # Candidate and admission

    def propose(self, *sources: Record, text: str = LESSON, **changes: Any) -> Record:
        options: dict[str, Any] = {
            "claim": changes.pop("claim", None) or self.claim(name=f"claim-{len(text)}-{len(sources)}"),
            "regression": (receipt(BEFORE, 1), receipt(AFTER, 0)), "author": AUTHOR, "now": T1,
            "decision": changes.pop("decision", None) or self.rights("storage", "author", *sources),
        }
        return self.memory.propose(
            Proposal(text, "arithmetic", tuple(sources), CHANGE), **{**options, **changes}
        )

    def summarize(self, text: str, parents: tuple[str, ...], *sources: Record, who: str = "author") -> Record:
        return self.memory.propose(
            Proposal(text, "arithmetic", (), None, parents), author=PEOPLE[who].id, now=T1,
            decision=self.rights("storage", who, *sources),
        )

    def admit(self, candidate: Record, *sources: Record, by: str = "reviewer", **changes: Any) -> Record:
        if changes.pop("look", True):
            self.look()
        envelope = candidate["envelope"]
        resource = {"id": envelope["subject"]["id"], "digest": envelope["digest"]}
        capability = self.capability(edge="e07", action=ADMIT, holder=KEEPER, resource=resource,
                                     expires_at=changes.pop("until", T2))
        options = {
            "review": self.review(by=by, action=ADMIT, resource=resource),
            "capability": capability, "now": T1,
            "request": self.signed_by("keeper", "trust.request", "capability_holder", {
                "capability": capability["record"]["envelope"]["digest"], "action": ADMIT, "resource": resource,
            }, "synthetic:admission-request"),
        }
        if "decision" not in changes:
            options["decision"] = self.rights("storage", "keeper", *sources)
        return self.memory.admit(candidate, **{**options, **changes})

    def lesson(self, *sources: Record, text: str = LESSON) -> str:
        """Propose and admit in one go."""
        return key_of(self.admit(self.propose(*sources, text=text), *sources))

    def read(self, key: str, *sources: Record, memory: Memory | None = None) -> bytes:
        decision = self.rights("retrieval", "reader", *sources)
        return (memory or self.memory).read(key, principal=READER, decision=decision, now=T1)

    def withdraw_item(self, target: str, by: str = "owner", role: str = "policy_owner") -> int:
        statement = self.signed_by(by, "admission.withdrawal", role, {"target": target, "reason": "rights"},
                                   "synthetic:withdrawal")
        return self.memory.withdraw(statement, T1)


class Registered(Library, ReviewWorld):
    """The same library with the real reviewer register (#6) in place of the test double."""

    def open(self, **changes: Any) -> Memory:
        return super().open(**{"qualified_for": self.register.qualified_for, **changes})

    def appointed(self, who: str, **changes: Any) -> None:
        self.register.appoint(self.appointment(who, ("arithmetic",), **changes), T0)

    def review(self, by: str = "reviewer", **changes: Any) -> Any:
        if by in PRINCIPALS:
            return super().review(by=by, **changes)
        payload = {"action": changes["action"], "resource": changes["resource"], "expires_at": LATER}
        return self.tell(by, "trust.review", "reviewer", "synthetic:trust.review", payload,
                         outcome="PASS", purpose="governance")

    def written_by(self, who: str, source: Record, text: str, by: str) -> str:
        """A lesson by ``who``, reviewed by ``by``."""
        candidate = self.propose(source, text=text, author=PEOPLE[who].id,
                                 decision=self.rights("storage", who, source))
        return key_of(self.admit(candidate, source, by=by))


def key_of(record: Record) -> str:
    return str(record["envelope"]["subject"]["id"])
