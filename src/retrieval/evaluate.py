"""Compare retrieval with plain lexical search on pinned repositories, offline.

python -m retrieval.evaluate --core DIR --os DIR [--show ID]

The questions were written by the author of this code while building it. They are a development set,
not evidence of performance on unseen questions.
"""

import argparse
import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from claim_graph import accept
from claim_graph.core import load_core
from fzkml_common import Ledger, Record, seal
from policy import RightsEngine
from repo_index import GitSource, RefTracker
from repo_index import build as build_index
from source_identity import make_identity
from trust_boundary import Authority, GovernanceStore, Principal

from . import Access, Corpus, Query, Service, claim_chunks, prompt
from .alike import load

QUESTIONS = Path(__file__).with_name("questions-1.0.0.json")
CORE, OS = "github.com/fzkml/fzkml", "github.com/fzkml/fzkml-os"
T0, T1 = "2030-01-01T00:00:00Z", "2030-01-01T00:01:00Z"
LATER = "2030-12-31T00:00:00Z"
READER, ACTOR = "worker:reader", {"id": "worker:retriever", "role": "retriever"}
OPERATIONS = ("rag", "retrieval")


class _Unchecked(Access):
    """Test double that permits everything. For measuring ranking only."""

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        return dict.fromkeys(identities, "unchecked")

    @contextmanager
    def hold(
        self, operations: Iterable[str], identities: Iterable[str], now: str
    ) -> Iterator[None]:
        yield


class Bench:
    """Pinned files with grants made up for this run. They say nothing about real rights."""

    def __init__(
        self,
        places: dict[str, tuple[str, str]],
        *,
        checked: bool = False,
        keep: Callable[[str, str], bool] = lambda name, path: True,
    ) -> None:
        """``checked`` sends every use through the real rights engine. The engine scans its whole
        ledger for each source, so that takes minutes for a few hundred files. Keep it small."""
        self.checked = checked
        self.store, self.ledger = GovernanceStore(), Ledger()
        self.authority = Authority(self.store)
        people = {
            "rights": Principal(
                "governance:rights", "governance", frozenset({"rights_reviewer"}), "org-a", LATER
            ),
            "reader": Principal(
                READER, "retrieval", frozenset({"rights_requester"}), "org-b", LATER
            ),
        }
        for name, person in people.items():
            self.authority.enroll(person, name, name.encode().ljust(32, b"-"), LATER)
        self.engine = RightsEngine(self.store, self.ledger, self.authority)
        self.corpus, self.refs = Corpus(), RefTracker()
        self.files: dict[tuple[str, str], Record] = {}
        self.sources: dict[str, GitSource] = {}
        self.service = Service(self.corpus, self.refs, ACTOR)
        with self.ledger.transaction():
            for number, (name, (directory, commit)) in enumerate(places.items()):
                self._add(number, name, GitSource(name, directory, commit), keep)
        self.places = places
        self.decisions = self._decide() if self.checked else []

    def _add(self, number: int, name: str, source: GitSource, keep: Callable[..., bool]) -> None:
        common = {
            "ecosystem": "git",
            "owner": "org:synthetic",
            "actor": ACTOR,
            "purpose": "retrieval",
            "observed_at": T0,
            "policy_epoch": 0,
        }
        repo = make_identity(
            type="repository",
            locator={"host": "github.com", "repository_id": str(number + 1)},
            revision=f"id:{number + 1}",
            content=None,
            **common,
        )
        self.engine.registry.observe(repo, origin=f"https://{name}", audience="public")
        locator = {"repository": repo["envelope"]["subject"]["id"], "object_format": "sha1"}
        index = build_index(source)
        self.sources[name] = source
        known, wanted = {}, {symbol["path"] for symbol in index.symbols.values()}
        for entry in source.entries:
            if entry.kind == "blob" and entry.path in wanted and keep(name, entry.path):
                file = make_identity(
                    type="git_blob",
                    locator=locator,
                    revision=entry.oid,
                    content=source.blob(entry.oid),
                    **common,
                )
                key = file["envelope"]["subject"]["id"]
                known[entry.path] = key
                if self.checked:
                    self.engine.registry.observe(file, origin=f"https://{name}", audience="public")
                self.files[name, entry.path] = file
        self.corpus.add(index, source.blob, known.get)
        self.refs.observe(name, "main", source.commit, set())
        self._claims(name, source, known)

    def _claims(self, name: str, source: GitSource, known: dict[str, str]) -> None:
        path = "claims/registry.json"
        if path not in known:
            return
        blobs = {entry.path: entry.oid for entry in source.entries}
        read = {key: source.blob(oid) for key, oid in blobs.items() if key.count("/") < 9}
        graph, _ = load_core(source.commit, read.__getitem__)
        record = seal(
            kind="claim.graph",
            subject_id="synthetic:core-claims",
            payload=graph.payload,
            purpose="evidence",
            actor=ACTOR,
            policy_epoch=0,
            created_at=T0,
        )
        claims = [key for key, node in graph.nodes.items() if node["kind"] == "proposition"]
        decisions = {
            key: accept(
                graph, key, reviews=[], authority=self.authority, now=T0, record=record, actor=ACTOR
            )
            for key in claims
        }
        where = {"id": name, "commit": source.commit, "tree": source.tree}
        for chunk in claim_chunks(read[path], path, where, known[path], decisions):
            self.corpus.put(chunk)

    def _decide(self) -> list[Record]:
        unique = {file["envelope"]["subject"]["id"]: file for file in self.files.values()}
        files = [unique[key] for key in sorted(unique)]
        with self.ledger.transaction():
            for number, file in enumerate(files):
                self.engine.record_grant(self._grant(number, file), T0)
        found = []
        for operation in OPERATIONS:
            for start in range(0, len(files), 200):
                found.append(
                    self.engine.decide(self._request(operation, files[start : start + 200]), T1)
                )
        return found

    def _signed(self, who: str, principal: str, role: str, **fields: Any) -> Any:
        return self.authority.sign(
            who,
            seal(
                actor={"id": principal, "role": role},
                policy_epoch=0,
                created_at=T0,
                purpose="governance",
                **fields,
            ),
        )

    def _grant(self, number: int, file: Record) -> Any:
        body = file["payload"]
        return self._signed(
            "rights",
            "governance:rights",
            "rights_reviewer",
            kind="rights.grant",
            subject_id=f"rights:grant:synthetic-{number}",
            payload={
                "schema_version": "1.0.0",
                "identity": file["envelope"]["subject"]["id"],
                "revision": body["revision"],
                "artifact_digest": body["artifact"]["digest"],
                "rights_holder": body["owner"],
                "effect": "permit",
                "status": "active",
                "operations": list(OPERATIONS),
                "principals": [READER],
                "purposes": ["evaluation"],
                "audience": "organization",
                "conditions": [],
                "verification": "VERIFIED",
                "proof_digest": body["artifact"]["digest"],
                "not_before": T0,
                "expires_at": LATER,
            },
        )

    def _request(self, operation: str, files: list[Record]) -> Any:
        return self._signed(
            "reader",
            READER,
            "rights_requester",
            kind="rights.request",
            subject_id="synthetic:request",
            payload={
                "schema_version": "1.0.0",
                "operation": operation,
                "declared_purpose": "evaluation",
                "audience": "organization",
                "accepted_conditions": [],
                "sources": [
                    {
                        "identity": file["envelope"]["subject"]["id"],
                        "revision": file["payload"]["revision"],
                        "artifact_digest": file["payload"]["artifact"]["digest"],
                    }
                    for file in files
                ],
            },
        )

    def access(self) -> Access:
        kind = Access if self.checked else _Unchecked
        return kind(self.engine, READER, "evaluation", "organization", self.decisions)

    def exact(self, passage: dict[str, Any]) -> bool:
        """The cited lines of the cited blob, read again from Git, hold the quoted text."""
        cited = passage["citation"]
        source = self.sources[cited["repository"]]
        entries = {entry.path: entry.oid for entry in source.entries}
        if (source.commit, source.tree, entries.get(cited["path"])) != (
            cited["commit"],
            cited["tree"],
            cited["blob"],
        ):
            return False
        first, last = cited["span"]
        text = source.blob(cited["blob"]).decode("utf-8", "replace").replace("\r\n", "\n")
        lines = text.split("\n")[first - 1 : last]
        if passage["evidence_class"] == "claim":
            return json.dumps(passage["text"]) in "\n".join(lines)
        return bool("\n".join(lines) == passage["text"])

    def ask(self, text: str, lexical_only: bool = False) -> Record:
        revisions = dict.fromkeys(self.places, "main")
        query = Query(text, revisions, max_characters=60_000, lexical_only=lexical_only)
        return self.service.retrieve(self.access(), query, T1)


def is_hit(passage: dict[str, Any], wanted: str) -> bool:
    """``wanted`` is ``path`` or ``path:first-last``. Any shared line counts."""
    path, _, span = wanted.partition(":")
    citation = passage["citation"]
    if citation["path"] != path:
        return False
    if not span:
        return True
    first, last = (int(part) for part in span.split("-"))
    return bool(citation["span"][0] <= last and first <= citation["span"][1])


def score(bench: Bench, questions: list[dict[str, Any]], lexical_only: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "answerable": 0,
        "found": 0,
        "first": 0,
        "passages": 0,
        "relevant": 0,
        "exact": 0,
        "unanswerable": 0,
        "abstained": 0,
        "wrongly_abstained": 0,
        "missed": [],
    }
    for item in questions:
        passages = bench.ask(item["question"], lexical_only)["payload"]["passages"]
        result["exact"] += sum(bench.exact(passage) for passage in passages)
        if not item["expect"]:
            result["unanswerable"] += 1
            result["abstained"] += not passages
            result["passages"] += len(passages)
            if passages:
                result["missed"].append(item["id"])
            continue
        hits = [any(is_hit(passage, want) for want in item["expect"]) for passage in passages]
        result["answerable"] += 1
        result["found"] += any(hits)
        result["first"] += bool(hits and hits[0])
        result["passages"] += len(hits)
        result["relevant"] += sum(hits)
        result["wrongly_abstained"] += not passages
        if not any(hits):
            result["missed"].append(item["id"])
    return result


def slice_of(name: str, path: str) -> bool:
    """A few dozen files, enough to compare checked with unchecked runs quickly."""
    return path.startswith(("crates/fzkml-boot-info/", "crates/fzkml-core/src/", "specs/m0/"))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--core", required=True)
    parser.add_argument("--os", required=True)
    parser.add_argument("--rights", action="store_true", help="compare with the rights engine on")
    parser.add_argument("--alike", action="store_true", help="with the word list of alike.py")
    parser.add_argument("--show", help="print the prompt for one question")
    arguments = parser.parse_args()
    asked = json.loads(QUESTIONS.read_text())
    pins = asked["commits"]
    places = {CORE: (arguments.core, pins[CORE]), OS: (arguments.os, pins[OS])}
    if arguments.rights:
        benches = [Bench(places, checked=checked, keep=slice_of) for checked in (True, False)]
        texts = [item["question"] for item in asked["questions"]][::8]
        pairs = [[bench.ask(text)["payload"]["passages"] for bench in benches] for text in texts]
        print(
            json.dumps(
                {
                    "files": len(benches[0].files),
                    "questions": len(texts),
                    "same_passages": sum(left == right for left, right in pairs),
                    "answered": sum(bool(left) for left, _ in pairs),
                }
            )
        )
        return
    bench = Bench(places)
    if arguments.alike:
        bench.service.alike = load()
    if arguments.show:
        text = next(q["question"] for q in asked["questions"] if q["id"] == arguments.show)
        pack = bench.ask(text)
        print(text, pack["envelope"]["decision"]["reasons"], sep="\n")
        if pack["payload"]["passages"]:
            print(prompt(pack))
        return
    print(
        json.dumps(
            {
                "files": len(bench.files),
                "passages_indexed": len(bench.corpus.chunks),
                "retrieval": score(bench, asked["questions"], False),
                "lexical_only": score(bench, asked["questions"], True),
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
