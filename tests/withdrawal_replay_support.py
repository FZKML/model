"""A single synthetic authority, actual holder APIs, and a content-free withdrawal receipt."""

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, verify
from memory.holders import CorpusHolder, Worker
from repo_index import MemorySource, RefTracker
from repo_index import build as build_index
from retrieval import Access, Corpus, Query, Service
from semantic_retrieval import SemanticService, Settings
from semantic_retrieval.synthetic import WordEmbedder
from specialization_plan import Lifecycle
from test_specialization_lifecycle import adapter, event, many, plan, split

from memory_support import AUTHOR, KEEPER, READER, SECOND, Library
from source_support import git, repository, subject
from trust_support import T1

TARGET, OTHER = "example.invalid/synthetic/target", "example.invalid/synthetic/unrelated"
PATH = "specs/valve.md"
MARKER = "invented-withdrawal-finch"
UNRELATED = "invented-unrelated-wren"
CONTENTS = {TARGET: f"# Valve routing\n\n## Rule\n\nThe valve routes the sample under the {MARKER} sign.\n",
            OTHER: f"# Valve routing\n\n## Rule\n\nThe valve routes the sample under the {UNRELATED} sign.\n"}
OPS = ("embedding", "rag", "redistribution", "retrieval", "storage", "training")
ACTOR = {"id": "worker:retriever", "role": "retriever"}
HOLDERS = frozenset({"lexical", "semantic_vectors", "context_handles", "memory", "memory_replica",
                     "exported_references", "adapter_lineage"})


def contains(pack: Record, identity: str) -> bool:
    return any(passage["source"] == identity for passage in pack["payload"]["passages"])


def permitted(action: Callable[[], Any]) -> bool:
    try:
        return bool(action())
    except ContractError:
        return False


class Drill:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.lib = Library(path)
        self.sources, self.grants = {}, {}
        for number, (project, content) in enumerate(CONTENTS.items(), 1):
            repo = self.lib.add(repository(number=str(9000 + number)))
            self.sources[project] = self.lib.add(git("blob", content.encode(), repo))
            if project == TARGET:
                self.target_repo = repo

            for operation in OPS:
                self.grants[project, operation] = self.lib.grant(self.sources[project], f"{number}-{operation}",
                    operations=[operation], principals=[AUTHOR, SECOND, KEEPER, READER, "worker:other"])
        self.sibling = self.lib.add(git("blob", b"invented complementary training item", self.target_repo))
        self.sibling_grant = self.lib.grant(self.sibling, "training-sibling", operations=["training"], principals=[READER])
        self.target = subject(self.sources[TARGET])
        self.independent = subject(self.sources[OTHER])
        self.key = self.lib.lesson(self.sources[TARGET])
        self.other_key = self.lib.lesson(self.sources[OTHER], text="Use a checked valve route for unrelated work.")
        self.derived = self.lib.memory.derive("cache", [self.key], f"Synthetic cache for {MARKER}".encode(), T1)
        self.lib.memory.backup(self.path / "stale-memory.db")
        self._adapter_events = self._planned_adapter()
        self.adapters = Lifecycle.replay(self._adapter_events)
        self._open_services()
        self.old = self.access()
        self.pack = self.lexical.retrieve(self.old, self.query(TARGET), T1)
        self.replica.fetch(self.derived, **self.memory_use())
        self.before = self.probe(self.old)
        if set(self.before) != HOLDERS or not all(self.before.values()):
            raise ContractError("holder_precondition_failed")
        other = self.access(by="other")
        if not contains(self.lexical.retrieve(other, self.query(TARGET), T1), self.target):
            raise ContractError("other_principal_precondition_failed")
        if permitted(lambda: self.lexical.export(other, self.pack, "publication", T1)):
            raise ContractError("cross_principal_export")

    def _open_services(self, prior_copies: dict[str, bytes] | None = None) -> None:
        self.corpus, self.refs = Corpus(), RefTracker()
        for project, content in CONTENTS.items():
            indexed = MemorySource(project, {PATH: content})
            identity = subject(self.sources[project])
            self.corpus.add(build_index(indexed), indexed.blob, lambda _path, identity=identity: identity)
            self.refs.observe(project, "main", indexed.commit, set())
        self.lexical = Service(self.corpus, self.refs, ACTOR)
        self.semantic = SemanticService(self.corpus, self.refs, ACTOR, embedder=WordEmbedder(64),
                                        settings=Settings(mode="fused", least_similarity=1))
        self.lexical_holder = CorpusHolder("lexical", self.corpus)
        self.replica = Worker("memory_replica", self.lib.memory)
        if prior_copies is not None:
            self.replica.copies.update(prior_copies)
            self.replica.connected = False
        self.lib.memory.holders = [self.lexical_holder, self.replica]

    def _planned_adapter(self) -> list[dict[str, Any]]:
        items = many("withdrawal-")
        source = split(items)["train"][0]
        items = [{**one, "source": self.target} if one["id"] == source else one for one in items]
        parts = split(items)
        sibling_item = next(item["id"] for item in items if item["id"] in parts["train"] and item["id"] != source)
        items = [{**item, "source": subject(self.sibling)} if item["id"] == sibling_item else item for item in items]
        parts = split(items)
        study = plan(parts)
        first = adapter("adapter:withdrawal-root", items, parts, study, chosen=[source, sibling_item])
        child = adapter("adapter:withdrawal-child", items, parts, study, parent=first["name"])
        return [event("items", items), event("split", parts), event("study", study), event("adapter", first), event("adapter", child)]

    def close(self) -> None:
        self.lib.close()

    def query(self, project: str) -> Query:
        return Query("What is the valve routing rule?", {project: "main"})

    def access(self, *, by: str = "reader", now: str = T1) -> Access:
        decisions = [self.lib.engine.decide(self.lib.ask(source, by=by, operation=operation), now)
                     for operation in OPS for source in self.sources.values()]
        if by == "reader":
            request = self.lib.ask(self.sibling, by=by, operation="training")
            decisions.append(self.lib.engine.decide(request, now))
        return Access(self.lib.engine, READER if by == "reader" else "worker:other", "internal_research", "organization", decisions)

    def memory_use(self) -> dict[str, Any]:
        return {"principal": READER, "decision": self.lib.rights("retrieval", "reader", self.sources[TARGET]), "now": T1}

    def adapter_eligible(self, access: Access | None = None, *, now: str = T1) -> bool:
        live = access if access is not None else self.access(now=now)
        try:
            with live.hold(("training",), (self.target, subject(self.sibling)), now):
                return self.adapters.standing()["adapters"]["adapter:withdrawal-child"] == "planned"
        except ContractError:
            return False

    def probe(self, access: Access, *, now: str = T1) -> dict[str, bool]:
        lexical = self.lexical.retrieve(access, self.query(TARGET), now)
        vectors = self.semantic.retrieve(access, self.query(TARGET), now)
        return {
            "lexical": contains(lexical, self.target),
            "semantic_vectors": contains(vectors, self.target) and self.semantic.kept()["vector_bytes"] > 0,
            "context_handles": permitted(lambda: self.lexical.export(access, self.pack, "local_model", now)),
            "exported_references": permitted(lambda: self.lexical.export(access, self.pack, "publication", now)),
            "memory": all(permitted(lambda: self.lib.memory.read(key, **self.memory_use()))
                          for key in (self.key, self.derived)),
            "memory_replica": permitted(lambda: self.replica.read(self.derived, **self.memory_use())),
            "adapter_lineage": self.adapter_eligible(access, now=now),
        }

    def assert_unrelated(self, access: Access) -> None:
        if not contains(self.lexical.retrieve(access, self.query(OTHER), T1), self.independent):
            raise ContractError("unrelated_retrieval_lost")
        if not self.lib.read(self.other_key, self.sources[OTHER]):
            raise ContractError("unrelated_memory_lost")

    def signed(self, target: str) -> Any:
        return self.lib.signed_by("owner", "admission.withdrawal", "policy_owner", {"target": target, "reason": "rights"},
                                  "synthetic:withdrawal-drill")

    def global_event(self, statement: Any) -> Record:
        self.lib.memory.withdraw(statement, T1)
        digest = statement["record"]["envelope"]["digest"]
        record = self.lib.store.records.head("admission.withdrawal_event", f"admission:withdrawal-event:{digest[7:]}")
        if record is None:
            raise ContractError("withdrawal_event_missing")
        return record

    def retire_adapter(self) -> None:
        sources = [identity for identity in (self.target, subject(self.sibling)) if self.lib.engine.source_withdrawn(identity)]
        if sources and self.adapters.standing()["adapters"]["adapter:withdrawal-root"] == "planned":
            self.adapters.apply(event("withdraw", {"sources": sources}))

    def restart(self) -> None:
        copied = dict(self.replica.copies)
        self.lib.close()
        self.lib = Library(str(self.path))
        # Both replay unopened checkpoints. Neither gets new permissions from the old bytes.
        self.adapters = Lifecycle.replay(self._adapter_events)
        self._open_services(copied)
        self.lib.memory.restore(self.path / "stale-memory.db")

    def dependencies(self) -> dict[str, Any]:
        """The known dependency edges exercised by the synthetic holder probes."""
        nodes = {
            "repository": {"record": subject(self.target_repo), "parents": []},
            "source": {"record": self.target, "parents": ["repository"]},
            "training_sibling": {"record": subject(self.sibling), "parents": ["repository"]},
            "lexical": {"record": None, "parents": ["source"]},
            "semantic_vectors": {"record": None, "parents": ["source"]},
            "context_handles": {"record": self.pack["envelope"]["digest"], "parents": ["lexical"]},
            "exported_references": {"record": None, "parents": ["context_handles"]},
            "memory": {"record": self.key, "parents": ["source"]},
            "answer_cache": {"record": self.derived, "parents": ["memory"]},
            "memory_replica": {"record": None, "parents": ["answer_cache"]},
            "adapter_root": {"record": "adapter:withdrawal-root", "parents": ["source", "training_sibling"]},
            "adapter_lineage": {"record": "adapter:withdrawal-child", "parents": ["adapter_root", "source"]},
        }
        return {name: nodes[name] for name in sorted(nodes)}

    def retained(self) -> dict[str, int | None]:
        return {"lexical": sum(len(chunk.text.encode()) for chunk in self.corpus.chunks.values() if chunk.identity == self.target),
                "semantic_vectors": self.semantic.kept()["vector_bytes"], "context_handles": None,
                "exported_references": None, "memory": None, "memory_replica": None, "adapter_lineage": None}

    def receipt(
        self, record: Record, after: dict[str, bool], states: dict[str, str], *, scope: str, purge: Record | None = None,
    ) -> Record:
        if set(after) != HOLDERS or set(states) != HOLDERS or set(self.before) != HOLDERS:
            raise ContractError("holder_coverage_missing")
        expected = set() if scope == "source" else HOLDERS - {"exported_references"}
        if {holder for holder, allowed in after.items() if allowed} != expected:
            raise ContractError("withdrawal_reconciliation_failed")
        kept = self.retained()
        cleared = {holder for holder in ("lexical", "semantic_vectors") if kept[holder] == 0}
        if purge is not None:
            verified = verify(purge)
            if verified["envelope"]["kind"] != "admission.purge" or verified["envelope"]["policy_epoch"] != self.lib.store.epoch:
                raise ContractError("purge_unconfirmed")
            if verified["payload"]["residual"] == 0:
                cleared.add("memory")
            cleared.update(place["name"] for place in verified["payload"]["holders"]
                           if place["name"] == "memory_replica" and place["state"] == "clean" and place["residual"] == 0)
        for holder, state in states.items():
            if state == "purged" and (after[holder] or holder not in cleared):
                raise ContractError("purge_unconfirmed")
        return seal(
            kind="admission.withdrawal_drill", subject_id=f"synthetic:{scope}-withdrawal-replay", purpose="synthetic_test",
            actor={"id": "producer:withdrawal-drill", "role": "producer"}, policy_epoch=self.lib.store.epoch, created_at=T1,
            inputs=[reference("authority_event", record), *([reference("purge", purge)] if purge is not None else [])],
            outcome="NO_DECISION", reasons=["synthetic_producer_replay"],
            payload={"schema_version": "1.0.0", "source": self.target, "scope": scope, "independent_acceptance": "NOT_OBTAINED",
                     "event": record["envelope"]["digest"],
                     "grants": [{"operation": operation, "digest": self.grants[TARGET, operation]["envelope"]["digest"]}
                                for operation in OPS],
                     "holders": [{"name": holder, "read_before": self.before[holder], "read_after": after[holder],
                                  "state": states[holder], "observed_bytes": kept[holder]} for holder in sorted(HOLDERS)]},
        )


def rehearse() -> dict[str, Any]:
    with TemporaryDirectory() as folder:
        drill = Drill(folder)
        try:
            grant = drill.lib.withdraw(drill.sources[TARGET], drill.grants[TARGET, "redistribution"])
            after_scoped = drill.probe(drill.access())
            scoped = drill.receipt(grant, after_scoped, {name: "denied" if name == "exported_references" else "unaffected"
                                                         for name in HOLDERS}, scope="operation")
            command = drill.signed(drill.target)
            source = drill.global_event(command)
            fresh = drill.access()
            after_source = drill.probe(fresh)
            drill.assert_unrelated(fresh)
            states = {name: "pending_purge" for name in HOLDERS}
            states.update(context_handles="denied", exported_references="unknown", adapter_lineage="denied")
            immediate = drill.receipt(source, after_source, states, scope="source")
            drill.replica.connected = False
            started = perf_counter_ns()
            first = drill.lib.memory.purge(T1)
            first_us = (perf_counter_ns() - started) // 1_000
            remote = {holder["name"]: holder["state"] for holder in first["payload"]["holders"]}
            if remote["memory_replica"] != "unreachable" or first["payload"]["complete"]:
                raise ContractError("unknown_holder_reported_purged")
            states.update(lexical="purged", semantic_vectors="purged", memory="purged", memory_replica="unknown")
            disconnected = drill.receipt(source, drill.probe(drill.access()), states, scope="source", purge=first)
            drill.restart()
            drill.replica.reconnect()
            drill.retire_adapter()
            started = perf_counter_ns()
            second = drill.lib.memory.purge(T1)
            recovery_us = (perf_counter_ns() - started) // 1_000
            if not second["payload"]["complete"]:
                raise ContractError("purge_unconfirmed")
            states = {name: "purged" for name in HOLDERS}
            states.update(context_handles="unknown", exported_references="unknown", adapter_lineage="denied")
            terminal = drill.receipt(source, drill.probe(drill.access()), states, scope="source", purge=second)
            duplicate = drill.global_event(command)
            again = drill.receipt(duplicate, drill.probe(drill.access()), states, scope="source", purge=second)
            if terminal != again:
                raise ContractError("replay_changed_terminal_state")
            return {"synthetic": True, "operation": scoped, "immediate": immediate, "disconnected": disconnected,
                    "terminal": terminal, "dependency_graph": drill.dependencies(),
                    "observed_purge_microseconds": [first_us, recovery_us]}
        finally:
            drill.close()


if __name__ == "__main__":
    print(canonical(rehearse()).decode("utf-8"))
