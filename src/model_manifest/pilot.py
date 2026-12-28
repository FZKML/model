"""Is everything in place for a first local comparison? The best answer allows a rehearsal, never a run (#162).

Nothing here starts an engine, opens a connection or fetches a file. A gap is reported as unknown and a refusal as denied,
because they need different people: a gap needs somebody to supply something, a refusal needs another plan.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256, verify
from observability.capacity import feasible, plan_capacity
from trust_boundary import Principal, verify_review

from .candidate import same_files
from .digests import build_digest, component_digest, tokenizer_digest, weights_digest
from .verify import Verifier

PLAN, HOST, PERMISSION, PREFLIGHT = (f"model.pilot_{name}" for name in ("plan", "host", "permission", "preflight"))
ACTION = "rehearse_pilot"
ROLES = ("coding", "generalist")
UNQUANTIZED = ("bf16", "f16", "f32")
_UNKNOWN = frozenset({
    "base_manifest_missing", "capacity_unassessed", "dataset_missing", "engine_lock_missing", "host_not_qualified", "index_missing",
    "not_provided", "review_missing", "rights_missing", "split_index_missing", "unknown_identity",
})
"""Codes that say something is absent. Every other code is a refusal."""
LIMITS = ("model_quality_unknown", "speed_and_memory_not_measured", "training_data_may_be_unknown")


@dataclass(frozen=True)
class Arm:
    """What was collected for one model. Whatever is missing stays ``None``."""

    manifest: Record | None = None
    attestation: Any = field(default=None, repr=False)
    candidate: Record | None = None
    layout: Record | None = None


@dataclass(frozen=True)
class Material:
    arms: Mapping[str, Arm] = field(default_factory=dict)
    host: Record | None = None
    host_approval: Any = field(default=None, repr=False)
    rights: Mapping[tuple[str, str], Record] = field(default_factory=dict, repr=False)
    review: Any = field(default=None, repr=False)
    permission: Any = field(default=None, repr=False)


def workload_digest(requests: Sequence[Record]) -> str:
    """The same for two arms exactly if they get the same prompts, limits, tools and sampling in the same order."""
    bodies = []
    for record in requests:
        verify(record)
        if record["envelope"]["kind"] != "inference.request":
            raise ContractError("wrong_record_kind")
        bodies.append({name: value for name, value in record["payload"].items() if name not in ("nonce", "profile")})
    return sha256(canonical(bodies))


def template_digest(manifest: Mapping[str, Any]) -> str:
    """The files that turn messages into tokens or set how tokens are chosen."""
    return component_digest(dict(manifest), ("chat_template", "generation_config", "tokenizer_config"))


def pinned(manifest: Record, candidate: Record, layout: Record, lock: bytes, **size: int) -> dict[str, Any]:
    """The part of a plan that describes one arm, taken from its records."""
    body = manifest["payload"]
    quantization = body["quantization"]
    return {
        **{name: _resource(record) for name, record in (("manifest", manifest), ("candidate", candidate))},
        "revision": candidate["payload"]["source"]["revision"], "build": build_digest(body), "tokenizer": tokenizer_digest(body),
        "template": template_digest(body), "runtime": _runtime(body), "engine_lock": sha256(lock),
        "precision": quantization["scheme"] if quantization else layout["payload"]["precision"],
        "layout": layout["envelope"]["digest"], **size,
    }


def pilot_plan(name: str, payload: dict[str, Any], *, created_at: str, policy_epoch: int) -> Record:
    record = seal(
        kind=PLAN, subject_id=f"model:pilot:{name}", payload={"schema_version": "1.0.0", "baseline": "retrieval_only", **payload},
        purpose="evidence", actor={"id": payload["proposer"], "role": "producer"}, policy_epoch=policy_epoch, created_at=created_at,
        outcome="NO_DECISION", reasons=["plan_only"], invalidated_by=["build_changed", "host_changed", "rights_changed", "runtime_changed"],
    )
    _roles(record)
    return record


def _roles(plan: Record) -> dict[str, dict[str, Any]]:
    verify(plan)
    if plan["envelope"]["kind"] != PLAN:
        raise ContractError("wrong_record_kind")
    arms = {item["role"]: item for item in plan["payload"]["arms"]}
    if tuple(item["role"] for item in plan["payload"]["arms"]) != ROLES:
        raise ContractError("arm_missing")
    # One build under two names would compare a model with itself.
    if len({item["build"] for item in arms.values()}) != len(arms):
        raise ContractError("same_build_twice")
    return arms


def _resource(record: Record) -> dict[str, str]:
    return {"id": record["envelope"]["subject"]["id"], "digest": record["envelope"]["digest"]}


def _runtime(manifest: Mapping[str, Any]) -> str:
    return str(next(item["artifact_digest"] for item in manifest["components"] if item["role"] == "runtime"))


def _given(value: Any) -> Any:
    if value is None:
        raise ContractError("not_provided")
    return value


class _Checks:
    """One look at one plan. Every check stands alone, so the report names everything that is wrong."""

    def __init__(self, plan: Record, material: Material, verifier: Verifier, now: str) -> None:
        self.arms = _roles(plan)
        self.plan, self.material, self.verifier, self.now = plan, material, verifier, now
        self.authority = verifier.authority
        self.found: list[dict[str, Any]] = []

    def note(self, check: str, arm: str | None, work: Callable[[], object]) -> None:
        state, code = "settled", None
        try:
            work()
        except ContractError as error:
            state, code = "unknown" if error.code in _UNKNOWN else "denied", error.code
        except (AttributeError, KeyError, TypeError):  # Not even the shape of what was asked for.
            state, code = "denied", "malformed_input"
        self.found.append({"check": check, "arm": arm, "state": state, "code": code})

    def everything(self) -> list[dict[str, Any]]:
        self.note("plan", None, self.live)
        self.note("host", None, self.host)
        self.note("sources", None, self.sources)
        self.note("review", None, self.review)
        self.note("permission", None, self.permission)
        for role, arm in self.arms.items():
            given = self.material.arms.get(role, Arm())
            for check, work in (
                ("manifest", self.manifest), ("revision", self.revision), ("tokenizer", self.tokenizer), ("quantization", self.quantization),
                ("engine", self.engine), ("capacity", self.capacity), ("rights", self.rights),
            ):
                self.note(check, role, lambda work=work, arm=arm, given=given: work(arm, given))  # type: ignore[misc]
        return self.found

    def live(self) -> None:
        envelope = self.plan["envelope"]
        if envelope["created_at"] > self.now:
            raise ContractError("issued_in_future")
        if self.now >= self.plan["payload"]["expires_at"]:
            raise ContractError("plan_expired")
        self.epoch(envelope)
        if self.authority.store.stopped:
            raise ContractError("stopped")

    def epoch(self, envelope: Mapping[str, Any]) -> None:
        if envelope["policy_epoch"] != self.authority.store.epoch:
            raise ContractError("stale_policy_epoch")

    def owner(self, principal: Principal, statement: Any) -> Mapping[str, Any]:
        """What a policy owner said. The owner has to sit in governance, and the statement has to be current."""
        if principal.plane != "governance":
            raise ContractError("owner_outside_governance")
        self.epoch(statement["record"]["envelope"])
        said: Mapping[str, Any] = statement["record"]["payload"]
        return said

    def approval(self) -> Mapping[str, Any]:
        given = _given(self.material.host_approval)
        said = self.owner(self.authority.verify(given, kind=HOST, role="policy_owner", now=self.now), given)
        if said["host"] != self.plan["payload"]["host"]:
            raise ContractError("host_mismatch")
        if self.now >= said["expires_at"]:
            raise ContractError("host_expired")
        return said

    def machine(self) -> Record:
        host: Record = _given(self.material.host)
        verify(host)
        if host["envelope"]["digest"] != self.plan["payload"]["host"]:
            raise ContractError("host_mismatch")
        return host

    def host(self) -> None:
        host, said = self.machine(), self.approval()
        if not host["envelope"]["created_at"] <= self.now < host["payload"]["expires_at"]:
            raise ContractError("host_expired")
        if said["qualification"] is None:
            raise ContractError("host_not_qualified")

    def sources(self) -> None:
        """Passages that would go to the model need their own right, like any other use."""
        for identity in self.plan["payload"]["sources"]:
            self.allowed(identity, "rag")

    def allowed(self, identity: str, operation: str) -> None:
        decision = self.material.rights.get((identity, operation))
        if decision is None:
            raise ContractError("rights_missing")
        principal = self.plan["payload"]["principal"]
        with self.verifier.engine.using(decision, principal=principal, operation=operation, identity=identity, now=self.now):
            pass

    def permission(self) -> Principal:
        given = _given(self.material.permission)
        principal = self.authority.verify(given, kind=PERMISSION, role="policy_owner", now=self.now)
        said = self.owner(principal, given)
        if said["plan"] != _resource(self.plan):
            raise ContractError("permission_mismatch")
        if self.now >= said["expires_at"]:
            raise ContractError("permission_expired")
        return principal

    def review(self) -> None:
        """The reviewer shares a controller with nobody who proposed, built or permitted this."""
        involved = [self.plan["payload"]["proposer"], self.plan["payload"]["principal"]]
        for role in self.arms:
            manifest = self.material.arms.get(role, Arm()).manifest
            if manifest is not None:
                involved.append(manifest["payload"]["builder"])
        apart = [self.authority.principal(name) for name in involved]
        for statement in (self.material.host_approval, self.material.permission):
            if statement is not None:
                apart.append(self.authority.principal(statement["record"]["envelope"]["actor"]["id"]))
        verify_review(
            self.authority, self.material.review, action=ACTION, resource=_resource(self.plan), apart_from=tuple(apart), now=self.now,
        )

    # One arm

    def body(self, arm: Mapping[str, Any], given: Arm) -> dict[str, Any]:
        manifest: Record = _given(given.manifest)
        verify(manifest)
        if _resource(manifest) != arm["manifest"]:
            raise ContractError("manifest_mismatch")
        body: dict[str, Any] = manifest["payload"]
        return body

    def manifest(self, arm: Mapping[str, Any], given: Arm) -> None:
        body = self.body(arm, given)
        self.verifier.manifest(_given(given.manifest), _given(given.attestation), self.now)
        if build_digest(body) != arm["build"]:
            raise ContractError("build_mismatch")

    def origin(self, given: Arm, body: dict[str, Any]) -> dict[str, Any]:
        """The build as it was published. For a converted one that is its base."""
        if body["quantization"] is None and not body["adapters"]:
            return body
        base = body["base_model"]
        if base is None:
            raise ContractError("base_manifest_missing")
        found: dict[str, Any] = self.verifier.evidence.record(base, "model.manifest", "base_manifest_missing")["payload"]
        return found

    def revision(self, arm: Mapping[str, Any], given: Arm) -> None:
        body, candidate = self.body(arm, given), _given(given.candidate)
        same_files(candidate, self.origin(given, body))
        if _resource(candidate) != arm["candidate"] or candidate["payload"]["source"]["revision"] != arm["revision"]:
            raise ContractError("revision_mismatch")

    def tokenizer(self, arm: Mapping[str, Any], given: Arm) -> None:
        body = self.body(arm, given)
        if tokenizer_digest(body) != arm["tokenizer"] or body["compatibility"]["tokenizer_digest"] != arm["tokenizer"]:
            raise ContractError("tokenizer_mismatch")
        if template_digest(body) != arm["template"]:
            raise ContractError("template_mismatch")
        # Without a template of its own, the engine would choose one.
        if not any(item["role"] in ("chat_template", "tokenizer_config") for item in body["components"]):
            raise ContractError("template_missing")

    def quantization(self, arm: Mapping[str, Any], given: Arm) -> None:
        body = self.body(arm, given)
        said = body["quantization"]
        if (arm["precision"] not in UNQUANTIZED) if said is None else (said["scheme"] != arm["precision"]):
            raise ContractError("precision_mismatch")
        if said is not None and said["source_weights_digest"] != weights_digest(self.origin(given, body)):
            raise ContractError("quantizer_mismatch")

    def engine(self, arm: Mapping[str, Any], given: Arm) -> None:
        if _runtime(self.body(arm, given)) != arm["runtime"]:
            raise ContractError("runtime_drift")
        check_lock(self.verifier.evidence.document(arm["engine_lock"], "engine_lock_missing"), arm["runtime"])
        if {"runtime": arm["runtime"], "engine_lock": arm["engine_lock"]} not in self.approval()["engines"]:
            raise ContractError("runtime_drift")

    def capacity(self, arm: Mapping[str, Any], given: Arm) -> None:
        """Calculated here again, so nobody can hand in a kinder report."""
        body, layout, host = self.body(arm, given), _given(given.layout), self.machine()
        verify(layout)
        said, digest = layout["payload"], layout["envelope"]["digest"]
        if digest != arm["layout"]:
            raise ContractError("layout_mismatch")
        for name, wanted in (("build", arm["build"]), ("runtime", arm["runtime"]), ("precision", arm["precision"])):
            if said.get(name) not in (None, wanted):
                raise ContractError("layout_mismatch")
        size = {name: arm[name] for name in ("context_tokens", "sequences", "batch_tokens")}
        report = plan_capacity(
            host, [layout], now=self.now, policy_epoch=self.authority.store.epoch,
            contexts=[size["context_tokens"]], sequences=[size["sequences"]], batches=[size["batch_tokens"]],
        )
        feasible(report, digest, **size)
        if said["weights_bytes"]["value"] < sum(item["size"] for item in body["components"] if item["role"] in ("weights", "adapter_weights")):
            raise ContractError("weights_understated")

    def rights(self, arm: Mapping[str, Any], given: Arm) -> None:
        self.body(arm, given)
        self.verifier.rights(_given(given.manifest), self.material.rights, self.plan["payload"]["principal"], self.now)


def check_lock(content: bytes, runtime: str) -> None:
    """A lock names the engine and every package by exact version and digest, sorted. A range is no lock."""
    try:
        lock = json.loads(content)
        packages = lock["packages"]
        names = [item["name"] for item in packages]
        exact = all(
            set(item) == {"name", "version", "digest"} and all(type(value) is str for value in item.values())
            and item["version"][:1].isdigit() and not set(item["version"]) & set("*<>=~^, ")
            and len(item["digest"]) == 71 and item["digest"].startswith("sha256:") and not set(item["digest"][7:]) - set("0123456789abcdef")
            for item in packages
        )
        good = set(lock) == {"runtime", "packages"} and bool(packages) and exact and names == sorted(set(names))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ContractError("engine_not_locked") from None
    if not good:
        raise ContractError("engine_not_locked")
    if lock["runtime"] != runtime:
        raise ContractError("runtime_drift")


def preflight(plan: Record, material: Material, verifier: Verifier, now: str) -> Record:
    """Look at everything, change nothing. The same input gives the same bytes."""
    checks = _Checks(plan, material, verifier, now).everything()
    states = {item["state"] for item in checks}
    status = "DENIED" if "denied" in states else "UNKNOWN" if "unknown" in states else "REHEARSAL_ONLY"
    return seal(
        kind=PREFLIGHT, subject_id=f"{plan['envelope']['subject']['id']}:preflight", purpose="evidence",
        actor={"id": "producer:pilot", "role": "producer"}, policy_epoch=verifier.authority.store.epoch, created_at=now,
        inputs=[reference("plan", plan)], outcome="DENY" if status == "DENIED" else "NO_DECISION", reasons=[status.lower()],
        invalidated_by=["build_changed", "host_changed", "rights_changed", "runtime_changed"],
        payload={
            "schema_version": "1.0.0", "plan": plan["envelope"]["digest"], "checked_at": now, "status": status,
            "authorizes_activation": False, "executed": False, "checks": checks, "limits": list(LIMITS),
        },
    )
