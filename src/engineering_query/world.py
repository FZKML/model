"""Load an invented world: repositories, readers, rights, rules and claims. Synthetic only.

This is the trusted side of the command line tool. The world file says who is signed in and what
they may read, and the real rights engine (#9) decides. A request can do neither.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import claim_graph
from fzkml_common import ContractError, Ledger, Record, loads, seal, sha256, validate
from policy import RightsEngine
from repo_index import Index, MemorySource, selection
from repo_index import build as build_index
from repo_index.text import split_lines
from retrieval import Access
from source_identity import make_identity
from spec_graph import Contract, Obligation, Rule
from trust_boundary import Authority, GovernanceStore, Principal

from .service import NEEDS, Engine
from .workspace import MAIN, Claims, Place, Revision, Specs, Workspace

SCHEMA = "engineering_query/world-1.0.0.json"
START, LATER = "2030-01-01T00:00:00Z", "2030-12-31T00:00:00Z"
ACTOR = {"id": "worker:engineering_query", "role": "retriever"}
_REVIEWER = Principal(
    "governance:rights", "governance", frozenset({"rights_reviewer"}), "synthetic-governance", LATER
)
_MISSING = Place("")
"""The place of a node whose text is gone at this commit. No caller may read it."""


def _key(person: str) -> str:
    return f"key_{sha256(person.encode())[7:39]}"


@dataclass
class World:
    data: dict[str, Any]
    now: str = field(init=False)
    engine: Engine = field(init=False)

    def __post_init__(self) -> None:
        validate(self.data, SCHEMA)
        self.now = self.data["now"]
        self.commits: dict[tuple[str, str], str] = {}
        """Commit by repository and revision name."""
        self.files: dict[tuple[str, str], list[Record]] = {}
        """Source identities by repository and path, over all revisions."""
        self.grants: dict[str, list[Record]] = {}
        self.store, self.ledger = GovernanceStore(), Ledger()
        self.authority = Authority(self.store)
        self._enroll(_REVIEWER)
        for row in self.data["people"]:
            role = frozenset({"rights_requester"})
            self._enroll(Principal(row["id"], "retrieval", role, row["organization"], LATER))
        self.rights = RightsEngine(self.store, self.ledger, self.authority)
        self.workspace = Workspace(self._controller)
        self.engine = Engine(self.workspace, ACTOR)
        with self.ledger.transaction():
            for number, repository in enumerate(self.data["repositories"], 1):
                self._add(number, repository)
        for grant in self.data["grants"]:
            self._grant(grant)

    @classmethod
    def load(cls, data: bytes) -> World:
        found = loads(data)
        if not isinstance(found, dict):
            raise ContractError("schema_violation", "world")
        return cls(found)

    # Rights

    def access(self, destination: str = "reader", now: str | None = None) -> Access:
        """The session of whoever the world file says is signed in, with a decision per file."""
        session = self.data["session"]
        unique = {
            record["envelope"]["subject"]["id"]: record
            for records in self.files.values() for record in records
        }
        decisions = [
            self._decide(session, operation, unique[key], now or self.now)
            for operation in NEEDS[destination]
            for key in sorted(unique)
            if key in self.grants  # Without any grant the answer is no.
        ]
        return Access(
            self.rights, session["principal"], session["purpose"], session["audience"], decisions
        )

    def withdraw_right(self, repository: str, path: str) -> None:
        """Withdraw every grant on every version of one file."""
        for record in self.files[repository, path]:
            key = record["envelope"]["subject"]["id"]
            self.grants[key] = [
                self._record(grant["payload"] | {"status": "withdrawn"},
                             grant["envelope"]["subject"]["id"], grant)
                for grant in self.grants[key]
            ]

    def _controller(self, author: str) -> str | None:
        try:
            return self.authority.principal(author).controller
        except ContractError:
            return None

    def _enroll(self, person: Principal) -> None:
        # The shared-secret stand-in of #5. These keys are derived from public names on purpose.
        self.authority.enroll(person, _key(person.id), sha256(person.id.encode())[7:39].encode(), LATER)

    def _signed(self, person: str, role: str, **fields: Any) -> Any:
        return self.authority.sign(_key(person), seal(
            actor={"id": person, "role": role}, policy_epoch=self.store.epoch, created_at=START,
            purpose="governance", **fields,
        ))

    def _grant(self, grant: dict[str, Any]) -> None:
        for (repository, path), records in sorted(self.files.items()):
            if repository != grant["repository"] or (
                grant["paths"] is not None and path not in grant["paths"]
            ):
                continue
            for record in records:
                body, key = record["payload"], record["envelope"]["subject"]["id"]
                held = self.grants.setdefault(key, [])
                number = sum(map(len, self.grants.values())) + 1
                held.append(self._record({
                    "schema_version": "1.0.0", "identity": key, "revision": body["revision"],
                    "artifact_digest": body["artifact"]["digest"], "rights_holder": body["owner"],
                    "effect": grant["effect"], "status": "active",
                    "operations": sorted(grant["operations"]),
                    "principals": sorted(grant["principals"]),
                    "purposes": sorted(grant["purposes"]), "audience": "organization",
                    "conditions": [], "verification": "VERIFIED",
                    "proof_digest": body["artifact"]["digest"], "not_before": START,
                    "expires_at": LATER,
                }, f"rights:grant:synthetic-{number}", None))

    def _record(self, payload: dict[str, Any], name: str, previous: Record | None) -> Record:
        return self.rights.record_grant(self._signed(
            _REVIEWER.id, "rights_reviewer", kind="rights.grant", subject_id=name,
            payload=payload, previous=previous,
        ), START)

    def _decide(
        self, session: dict[str, str], operation: str, record: Record, now: str
    ) -> Record:
        body = record["payload"]
        return self.rights.decide(self._signed(
            session["principal"], "rights_requester", kind="rights.request",
            subject_id="synthetic:request", payload={
                "schema_version": "1.0.0", "operation": operation,
                "declared_purpose": session["purpose"], "audience": session["audience"],
                "accepted_conditions": [], "sources": [{
                    "identity": record["envelope"]["subject"]["id"], "revision": body["revision"],
                    "artifact_digest": body["artifact"]["digest"],
                }],
            },
        ), now)

    # Repositories

    def _add(self, number: int, data: dict[str, Any]) -> None:
        name = data["id"]
        repo = self._identity("repository", {
            "host": "example.invalid", "repository_id": str(number)}, f"id:{number}", None)
        self.rights.registry.observe(repo, origin=f"https://{name}", audience="public")
        locator = {"repository": repo["envelope"]["subject"]["id"], "object_format": "sha1"}
        chosen = selection({row["package"]: row["features"] for row in data["features"]})
        specs, files = _specs(data), dict[str, str]()
        built: dict[str, tuple[MemorySource, dict[str, str], Index]] = {}
        known: dict[str, Record] = {}
        for revision in data["revisions"]:
            for row in revision["files"]:
                if row["lines"] is None:
                    files.pop(row["path"], None)
                else:
                    files[row["path"]] = "".join(f"{line}\n" for line in row["lines"])
            source = MemorySource(name, dict(files), f"synthetic {revision['name']}")
            identities = {}
            for entry in source.entries:
                if entry.oid not in known:
                    known[entry.oid] = self._identity(
                        "git_blob", locator, entry.oid, source.blob(entry.oid))
                    self.rights.registry.observe(
                        known[entry.oid], origin=f"https://{name}", audience="public")
                record = known[entry.oid]
                identities[entry.path] = record["envelope"]["subject"]["id"]
                held = self.files.setdefault((name, entry.path), [])
                if record not in held:
                    held.append(record)
            if revision["name"] in built:
                raise ContractError("duplicate_revision")
            built[revision["name"]] = source, identities, build_index(source, chosen)
            self.commits[name, revision["name"]] = source.commit
            self.workspace.refs.observe(name, MAIN, source.commit, set(self.commits.values()))
        nodes = {
            label: {row["id"]: _located(row, source, index)
                    for row in data["claims"]["nodes"]}
            for label, (source, _, index) in built.items()
        }
        for label, (source, identities, _) in built.items():
            claims = _claims(data["claims"], nodes, label, source.commit)
            self.workspace.add(Revision(source, identities, chosen, specs, claims))

    @staticmethod
    def _identity(
        type: str, locator: dict[str, Any], revision: str, content: bytes | None
    ) -> Record:
        return make_identity(
            type=type, ecosystem="synthetic", owner="org:synthetic", locator=locator,
            revision=revision, content=content, actor=ACTOR, purpose="retrieval",
            observed_at=START, policy_epoch=0,
        )


# Rules


def _reader(value: dict[str, Any]) -> Callable[[re.Match[str]], dict[str, Any]]:
    kind, names = value["type"], {row["text"]: row["value"] for row in value.get("map", ())}

    def read(match: re.Match[str]) -> dict[str, Any]:
        if kind == "interval":
            return {"type": kind, "low": int(match[1]), "high": int(match[2]),
                    "unit": value["unit"], "stage": value["stage"]}
        if kind == "check":
            return {"type": kind, "coverage": value["coverage"]}
        if kind == "parameter":
            number = re.fullmatch(r"-?\d{1,15}", match[1])
            return {"type": kind, "value": int(match[1]) if number else match[1]}
        # An unlisted text raises KeyError, which the graph records as unrecognized.
        return {"type": kind, {"rounding": "mode", "overflow": "policy"}[kind]: names[match[1]]}

    return read


def _specs(data: dict[str, Any]) -> Specs:
    for row in data["rules"]:
        needed = {"interval": {"unit", "stage"}, "check": {"coverage"}}.get(row["value"]["type"], set())
        if not needed <= row["value"].keys():
            raise ContractError("invalid_rule")
        try:
            groups = re.compile(row["pattern"]).groups
        except re.error:
            raise ContractError("invalid_rule") from None
        if groups < {"interval": 2, "check": 0}.get(row["value"]["type"], 1):
            raise ContractError("invalid_rule")
    return Specs(
        tuple(Contract(row["id"], row["path"], row["version"]) for row in data["contracts"]),
        tuple(
            Rule(row["contract"], row["about"], row["name"], row["path"], row["pattern"],
                 _reader(row["value"]), row["role"], covers=tuple(row["covers"]))
            for row in data["rules"]
        ),
        tuple(
            Obligation(row["contract"], row["name"], row["statement"], tuple(row["depends"]),
                       tuple((item["node"], item["method"]) for item in row["discharged"]))
            for row in data["obligations"]
        ),
    )


# Claims


def _located(row: dict[str, Any], source: MemorySource, index: Index) -> tuple[Place, str]:
    """Where a node stands at one commit, and the digest of its text there."""
    path, wanted = row["place"]["path"], row["place"]["symbol"]
    blobs = {entry.path: entry.oid for entry in source.entries}
    if path not in blobs:
        return _MISSING, sha256(b"")
    lines = split_lines(source.blob(blobs[path]).decode())
    if wanted is None:
        # Cite the line that states the node, if the file names it. Otherwise the whole file.
        at = [n for n, line in enumerate(lines, 1) if f'"{row["id"]}"' in line]
        first, last = (at[0], at[0]) if at else (1, len(lines))
        place = Place(path, None, (first, last)) if at else Place(path)
    else:
        found = [item for item in index.find(wanted) if item["path"] == path]
        if len(found) > 1:
            raise ContractError("claim_place_ambiguous")
        if not found:
            return _MISSING, sha256(b"")
        place, (first, last) = Place(path, found[0]["key"]), found[0]["span"]
    return place, sha256("\n".join(lines[first - 1 : last]).encode())


def _claims(
    data: dict[str, Any], placed: dict[str, dict[str, tuple[Place, str]]], label: str, commit: str
) -> Claims | None:
    if not data["nodes"]:
        return None

    def make(row: dict[str, Any], at: str) -> claim_graph.graph.Node:
        about = row["scope"]
        return claim_graph.node(
            row["id"], row["kind"], commit, placed[at][row["id"]][1], author=row["author"],
            method=row["method"], outcome=row["outcome"], limitations=row["limitations"],
            scope=about and claim_graph.scope(
                about["subject"], about["revision"], about["predicate"], about["property"],
                about["quantifier"], {item["name"]: item["values"] for item in about["parameters"]},
            ),
        )

    rows = {row["id"]: row for row in data["nodes"]}
    edges = []
    for row in data["edges"]:
        if row["seen_at"] not in placed or not {row["from"], row["to"]} <= rows.keys():
            raise ContractError("unknown_node", "claims")
        ends = (make(rows[row[end]], row["seen_at"]) for end in ("from", "to"))
        edges.append(claim_graph.edge(row["relation"], *ends))
    graph = claim_graph.Graph([make(row, label) for row in rows.values()], edges)
    return Claims(graph, {key: placed[label][key][0] for key in rows})
