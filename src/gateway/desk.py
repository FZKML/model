"""An invented host for the answering pipeline: a model without weights, a lease and signed permissions.

Everything here is made up and offline. The keys are derived from public names on purpose, and the model is a
mock that copies lines out of its prompt, so an answer shows how the pipeline works and nothing about a model.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from broker import Broker
from engineering_query import World
from engineering_query.world import ACTOR, LATER, START
from fzkml_common import Record, seal, sha256
from model_manifest import (
    Evidence,
    Verifier,
    build_digest,
    component_digest,
    tokenizer_digest,
)
from source_identity import make_identity
from trust_boundary import Gate, Principal

from .answering import INSTRUCTIONS, TYPED_INSTRUCTIONS, Answerer, Session
from .gateway import Gateway
from .mock import MockProvider
from .provider import Call, Identity, Reply

_UNTIL = "2030-01-01T00:30:00Z"
_FILES = (
    ("card.md", "model_card", "markdown"), ("config.json", "config", "json"), ("licence.txt", "license", "text"),
    ("provenance.json", "provenance", "in_toto_json"), ("runtime.img", "runtime", "runtime_image"),
    ("sbom.json", "sbom", "spdx_json"), ("tokenizer.json", "tokenizer", "json"),
    ("weights.safetensors", "weights", "safetensors"),
)
_PEOPLE = {
    "issuer": Principal("governance:issuer", "governance", frozenset({"capability_issuer"}), "synthetic-governance", LATER),
    "owner": Principal("governance:owner", "governance", frozenset({"policy_owner"}), "synthetic-governance", LATER),
    "reviewer": Principal("reviewer:model", "governance", frozenset({"reviewer"}), "synthetic-review", LATER),
    "builder": Principal("builder:model", "execution", frozenset({"model_builder"}), "synthetic-builder", LATER),
}
_BUDGET = {"actions": 1000, "cpu_seconds": 0, "tokens": 1 << 24, "output_bytes": 1 << 26, "cost_microunits": 1 << 24}


class Words:
    """Counts words, as ``MockProvider`` does."""

    def __init__(self, tokenizer: str, template: str) -> None:
        self.tokenizer_digest, self.template_digest = tokenizer, template

    def count(self, call: Call) -> int:
        return sum(len(item.text.split()) for item in call.messages)


class CopyingModel(MockProvider):
    """Reads the passages from its prompt and says of each where it stands, with its first line as the quote."""

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        if self.script:
            return super().complete(call, step)
        self.calls.append(call)
        typed = call.messages[0].text == TYPED_INSTRUCTIONS
        statements: list[dict[str, Any]] = []
        for message in call.messages:
            step()
            if message.source is None:
                continue
            passage = json.loads(message.text)
            line = next(line for line in passage["text"].split("\n") if line.strip())
            if len(statements) < 8 and len(line.strip()) >= 8:
                if typed and "definition" in passage["roles"] and len(passage["text"]) <= 4000:
                    statements.append({
                        "claim": {
                            "subject": {"repository": passage["repository"], "revision": passage["commit"],
                                        "id": passage["symbol"], "evidence_revision": None},
                            "predicate": "indexed_definition", "value": True, "unit": None,
                            "basis": None, "assumptions": [],
                        },
                        "quotes": [{"passage": passage["passage"], "text": passage["text"]}],
                    })
                    continue
                name = passage["symbol"].rsplit("::", 1)[-1].rsplit("#", 1)[-1]
                role = " and ".join(passage["roles"]).replace("_", " ")
                where = "Core" if passage["repository"].endswith("/core") else "OS"
                statements.append({
                    "text": f"In {where}, {name} ({role}) stands in {passage['path']}.",
                    "quotes": [{"passage": passage["passage"], "text": line[:200]}],
                })
        text = json.dumps({"schema_version": "1.1.0" if typed else "1.0.0",
                           "insufficient": not statements, "statements": statements})
        counted = sum(len(item.text.split()) for item in call.messages)
        return Reply(self.identity, "stop", text, (), counted, len(text.split()))


@dataclass
class Desk(World):
    """The invented repositories of ``engineering_query``, with somebody who may also ask a model about them."""

    script: Iterable[Any] = ()

    def __post_init__(self) -> None:
        super().__post_init__()
        for person in _PEOPLE.values():
            self._enroll(person)
        self.caller = self.data["session"]["principal"]
        self.serial = 0
        gate = Gate(self.store, self.ledger, self.authority)
        self.heads = {repository: commit for (repository, _), commit in self.commits.items()}
        self.broker = Broker(gate, self.heads.get)
        self.model = self._model()
        manifest = self.model[0]["payload"]
        self.identity = Identity(
            "local", "local:mock", "mock", "1.0.0", manifest["name"], build_digest(manifest),
            manifest["compatibility"]["tokenizer_digest"], sha256(INSTRUCTIONS.encode()), 4096,
        )
        self.provider = CopyingModel(self.identity, self.script)
        verifier = Verifier(self.rights, self.authority, self.evidence)
        self.gateway = Gateway(self.broker, gate, verifier, self.provider, lambda: self.now)
        self.answerer = Answerer(self.engine, self.gateway)
        self.lease = self._lease()

    def _enroll(self, person: Principal) -> None:
        if person.id == self.data["session"]["principal"]:
            # The one who asks also holds a lease and capabilities. Nobody else in this world does.
            person = replace(
                person, plane="execution", roles=person.roles | {"capability_holder", "specialist"})
        super()._enroll(person)

    def session(self, **limits: Any) -> Session:
        return Session(
            self.access("local_model"), self, self.profile(**limits),
            Words(str(self.identity.tokenizer_digest), str(self.identity.template_digest)), self.model,
        )

    def question(self, query: dict[str, Any], **changes: Any) -> dict[str, Any]:
        return {
            "schema_version": "1.0.0", "query": {**query, "destination": "local_model"}, "max_input_tokens": 3000,
            "max_output_tokens": 600, "seed": 0, "fallback": "none", "nonce": self._nonce(), **changes,
        }

    # What governance and the broker say

    def profile(self, **changes: Any) -> Any:
        manifest = self.model[0]["envelope"]
        return self._say("owner", "policy_owner", "inference.profile", "synthetic:profile", {
            **{name: getattr(self.identity, name) for name in Identity.__dataclass_fields__},
            "manifest": {"id": manifest["subject"]["id"], "digest": manifest["digest"]},
            "max_data_class": "internal", "max_output_tokens": 1000, "timeout_seconds": 60,
            "price": {"input_microunits_per_kilotoken": 0, "output_microunits_per_kilotoken": 0},
            "tools": [], "expires_at": LATER, **changes,
        })

    def read(self, evidence: Record) -> tuple[Any, Any]:
        return self._crossing("e04", "read_context", _named(evidence))

    def infer(self, request: Record, now: str) -> Record:
        body = request["payload"]
        return self.broker.authorize(self._ask("task.action", {
            "lease": self.lease, "operation": "request_inference", "paths": [],
            "subject": request["envelope"]["digest"], "nonce": self._nonce(),
            "ceiling": {"actions": 1, "cpu_seconds": 0, "tokens": 4096 + body["max_output_tokens"],
                        "output_bytes": 1 << 16, "cost_microunits": 0},
        }), now).receipt

    def _lease(self) -> str:
        repository = self.data["repositories"][0]["id"]
        proposal = seal(
            kind="task.proposal", subject_id="synthetic:proposal", purpose="governance", policy_epoch=0,
            actor={"id": self.caller, "role": "capability_holder"}, created_at=START, payload={
                "schema_version": "1.0.0", "task": "synthetic:questions", "agent": self.caller,
                "role": "specialist", "repository": repository, "base_sha": self.heads[repository],
                "mode": "read", "paths": ["."], "operations": ["request_inference"], "worker_profile": None,
                "budget": _BUDGET, "parent": None, "nonce": self._nonce(), "expires_at": _UNTIL,
            },
        )
        resource = {"id": "synthetic:questions", "digest": proposal["envelope"]["digest"]}
        granted = self.broker.acquire(proposal, *self._crossing("e05", "run_task", resource), self.now)
        assert granted.lease is not None, granted.reason
        return str(granted.lease["envelope"]["subject"]["id"])

    def _crossing(self, edge: str, action: str, resource: dict[str, str]) -> tuple[Any, Any]:
        self.serial += 1
        capability = self._say("issuer", "capability_issuer", "trust.capability", f"synthetic:capability:{self.serial}", {
            "edge": edge, "action": action, "holder": self.caller, "resource": resource, "data_class": "internal",
            "not_before": START, "expires_at": "2030-01-01T00:05:00Z",
        })
        return self._ask("trust.request", {
            "capability": capability["record"]["envelope"]["digest"], "action": action, "resource": resource,
        }), capability

    def _ask(self, kind: str, payload: dict[str, Any]) -> Any:
        return self._signed(
            self.caller, "capability_holder", kind=kind, subject_id=f"synthetic:{kind}",
            payload={"schema_version": "1.0.0", **payload})

    def _say(self, who: str, role: str, kind: str, name: str, payload: dict[str, Any], **more: Any) -> Any:
        return self._signed(
            _PEOPLE[who].id, role, kind=kind, subject_id=name, payload={"schema_version": "1.0.0", **payload}, **more)

    def _nonce(self) -> str:
        self.serial += 1
        return f"{self.serial:032x}"

    # The model that does not exist

    def _model(self) -> tuple[Record, Any, Any]:
        self.evidence = Evidence({}, {})
        files = []
        for name, role, format in _FILES:
            source = self._file(name, f"synthetic {name}".encode(), "model")
            stored = source["payload"]["artifact"]
            files.append({
                "name": name, "role": role, "identity": source["envelope"]["subject"]["id"], "format": format,
                "shard": {"index": 1, "count": 1} if role == "weights" else None,
                "artifact_digest": stored["digest"], "size": stored["size"],
                "license": {"expression": "NOASSERTION", "evidence_digest": None},
            })
        tested = self._dataset()
        manifest: dict[str, Any] = {
            "schema_version": "1.0.0", "name": "synthetic/copying", "components": files,
            "compatibility": {"config_vocabulary_size": 1, "tokenizer_vocabulary_size": 1},
            "quantization": None, "adapters": [], "base_model": None,
            "datasets": [{"dataset": _named(tested), "use": "evaluation", "splits": ["main"]}],
            "training_data_disclosure": "complete", "loads_repository_code": False, "builder": _PEOPLE["builder"].id,
        }
        manifest["compatibility"].update(
            config_digest=component_digest(manifest, ("config",)), tokenizer_digest=tokenizer_digest(manifest))
        record = self._keep("model.manifest", "synthetic:model:copying", manifest)
        build = build_digest(manifest)
        return (
            record,
            self._say("builder", "model_builder", "model.attestation", "synthetic:attestation", {
                "build_digest": build, "manifest": _named(record)}),
            self._say("reviewer", "reviewer", "model.qualification", "synthetic:qualification", {
                "build_digest": build, "expires_at": LATER,
                "evaluations": [{"dataset": _named(tested), "splits": ["main"]}]}, outcome="PASS"),
        )

    def _dataset(self) -> Record:
        index = (sha256(b"synthetic")[7:] + "\n").encode()
        source = self._file("test", index, "dataset")
        digest = source["payload"]["artifact"]["digest"]
        return self._keep("model.dataset", "synthetic:dataset:test", {
            "schema_version": "1.0.0", "name": "test", "preprocessing_digest": None,
            "license": {"expression": "NOASSERTION", "evidence_digest": None},
            "splits": [{
                "name": "main", "identity": source["envelope"]["subject"]["id"], "artifact_digest": digest,
                "records": 1, "index_digest": digest,
            }],
        })

    def _file(self, name: str, content: bytes, kind: str) -> Record:
        record = make_identity(
            type="acquired_artifact", ecosystem="synthetic", owner="org:synthetic", revision="r1",
            locator={"name": name, "artifact_class": kind}, content=content, actor=ACTOR, purpose="storage",
            observed_at=START, policy_epoch=0,
        )
        self.rights.registry.observe(record, origin="https://example.invalid/model", audience="public")
        self.evidence.documents[record["payload"]["artifact"]["digest"]] = content  # type: ignore[index]
        return record

    def _keep(self, kind: str, name: str, payload: dict[str, Any]) -> Record:
        record = seal(
            kind=kind, subject_id=name, payload=payload, purpose="evidence", policy_epoch=0, created_at=START,
            actor={"id": _PEOPLE["builder"].id, "role": "model_builder"},
        )
        self.evidence.records[record["envelope"]["digest"]] = record  # type: ignore[index]
        return record


def _named(record: Record) -> dict[str, str]:
    return {"id": record["envelope"]["subject"]["id"], "digest": record["envelope"]["digest"]}
