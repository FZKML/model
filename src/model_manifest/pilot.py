"""Offline inspection for the first local pilot. Nothing here loads a model or runs inference."""

import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify
from gateway.provider import Identity, Reply
from intake import Acquisitions
from observability import plan_capacity

from . import candidate
from .build_profile import RuntimePin, describe_build
from .digests import build_digest, component_digest, tokenizer_digest
from .verify import Verifier

PREFLIGHT = "model.pilot_preflight"
_UNASSESSED = {
    "acquisition_review_missing", "budget_unassessed", "capacity_unassessed", "candidate_bytes_missing", "dependency_lock_missing",
    "config_missing", "evaluation_missing", "host_review_missing", "license_unstated", "review_missing",
    "rights_missing", "runtime_profile_missing", "training_data_unknown",
}


@dataclass(frozen=True)
class ReplayBudget:
    max_cost_micros: int
    max_wall_ms: int
    max_output_tokens: int


@dataclass(frozen=True)
class EngineLock:
    backend: str
    revision: str
    artifact: str
    dependencies: str
    context_tokens: int
    batch_tokens: int
    sequences: int
    precision: str
    budget: ReplayBudget | None = None


def engine_digest(lock: EngineLock) -> str:
    pins = asdict(lock)
    if lock.budget is None:
        del pins["budget"]  # Preserve the fingerprint of older recorded locks.
    return sha256(canonical(pins))


def require_budget(lock: EngineLock) -> ReplayBudget:
    budget = lock.budget
    if budget is None:
        raise ContractError("budget_unassessed")
    if (
        type(budget.max_cost_micros) is not int or budget.max_cost_micros < 0
        or any(type(limit) is not int or limit < 1 for limit in (budget.max_wall_ms, budget.max_output_tokens))
    ):
        raise ContractError("invalid_budget")
    return budget


@dataclass(frozen=True)
class Custody:
    intake: Acquisitions
    acquisitions: Mapping[str, str]


@dataclass(frozen=True)
class Material:
    manifest: Record
    attestation: Any
    qualification: Any
    rights: Mapping[tuple[str, str], Record]
    principal: str
    verifier: Verifier
    engine: EngineLock
    host: Record
    layout: Record
    expected: Identity
    expires_at: str
    runtime_pin: RuntimePin | None = None
    custody: Custody | None = None


def _check(record: Record, kind: str) -> None:
    verify(record)
    if record["envelope"]["kind"] != kind:
        raise ContractError("wrong_record_kind")


def _pin_candidate(nomination: Record, material: Material) -> None:
    model = material.manifest["payload"]
    published = nomination["payload"]
    if published["license"] in (None, "NOASSERTION"):
        raise ContractError("license_unstated")
    if published["gated"] or published["needs_own_code"] or model["loads_repository_code"]:
        raise ContractError("candidate_incompatible")
    candidate.same_files(nomination, model)
    parts = {piece["name"]: piece for piece in model["components"]}
    for item in published["files"]:
        if not item["role"]:
            continue
        part = parts[candidate.part_name(item["path"])]
        registered = material.verifier.engine.registry.require(part["identity"])["payload"]
        if registered["revision"] != published["source"]["revision"]:
            raise ContractError("candidate_revision_mismatch")
        if (
            part["license"]["expression"].casefold() != published["license"].casefold()
            or part["license"]["evidence_digest"] is None
        ):
            raise ContractError("license_mismatch")
        if item["sha256"] is None:
            data = material.verifier.evidence.document(part["artifact_digest"], "candidate_bytes_missing")
            candidate.check_bytes(nomination, item["path"], data)


def _identity(material: Material) -> None:
    expected, engine = material.expected, material.engine
    model = material.manifest["payload"]
    artifact = next(part["artifact_digest"] for part in model["components"] if part["role"] == "runtime")
    if not re.fullmatch(r"[a-f0-9]{40}", engine.revision):
        raise ContractError("runtime_revision_unpinned")
    if (expected.destination, expected.backend, expected.backend_version, expected.context_tokens, engine.artifact) != (
        "offline", engine.backend, engine.revision, engine.context_tokens, artifact,
    ):
        raise ContractError("runtime_mismatch")
    if expected.build_digest != build_digest(model):
        raise ContractError("build_mismatch")
    if expected.tokenizer_digest != tokenizer_digest(model):
        raise ContractError("tokenizer_mismatch")
    template_parts = ("chat_template", "tokenizer_config")
    if not any(item["role"] in template_parts for item in model["components"]):
        raise ContractError("template_missing")
    if expected.template_digest != component_digest(model, template_parts):
        raise ContractError("template_mismatch")
    material.verifier.evidence.document(engine.dependencies, "dependency_lock_missing")


def _qualification(material: Material, now: str) -> None:
    if material.qualification is None:
        raise ContractError("review_missing")
    material.verifier.qualified(material.manifest, material.attestation, material.qualification, now)
    assessed = material.qualification["record"]["payload"]["evaluations"]
    declared = {
        (use["dataset"]["digest"], split) for use in material.manifest["payload"]["datasets"]
        if use["use"] == "evaluation" for split in use["splits"]
    }
    if any((row["dataset"]["digest"], split) not in declared for row in assessed for split in row["splits"]):
        raise ContractError("evaluation_missing")


def _verified_custody(material: Material, custody: Custody, now: str) -> list[Record]:
    engine = material.verifier.engine
    if custody.intake.store is not engine.store or custody.intake.ledger is not engine.ledger:
        raise ContractError("different_store")
    evidence = []
    for identity, operation in sorted(material.verifier.required_rights(material.manifest)):
        if operation != "storage":
            continue
        acquisition = custody.acquisitions.get(identity)
        if acquisition is None:
            raise ContractError("acquisition_review_missing")
        artifact = engine.registry.require(identity)["payload"]["artifact"]
        record = custody.intake.verify_custody(
            acquisition, material.rights[(identity, operation)], identity=identity, artifact_digest=artifact["digest"], now=now,
        )
        evidence.append(record)
    return evidence


def _capacity(material: Material, now: str, epoch: int) -> Record:
    _check(material.host, "metrics.host")
    _check(material.layout, "metrics.layout")
    engine = material.engine
    host, layout = material.host, material.layout["payload"]
    if not host["envelope"]["created_at"] <= now < host["payload"]["expires_at"]:
        raise ContractError("host_expired")
    if any(record["envelope"]["policy_epoch"] != epoch for record in (host, material.layout)):
        raise ContractError("stale_policy_epoch")
    if layout["build"] != material.expected.build_digest or layout["runtime"] != engine.artifact or layout["precision"] != engine.precision:
        raise ContractError("layout_mismatch")
    if any(type(n) is not int or n < 1 for n in (engine.context_tokens, engine.sequences, engine.batch_tokens)):
        raise ContractError("invalid_capacity_limits")
    report = plan_capacity(
        host, [material.layout], now=now, policy_epoch=epoch, contexts=(engine.context_tokens,),
        sequences=(engine.sequences,), batches=(engine.batch_tokens,),
    )
    build = report["payload"]["builds"][0]
    if build["status"] == "UNASSESSED":
        raise ContractError("capacity_unassessed")
    if not build["combinations"][0]["feasible"]:
        raise ContractError("capacity_exceeded")
    return report


def preflight(nomination: Record, *, route: str, now: str, policy_epoch: int, material: Material | None = None) -> Record:
    """Check a nomination against offline evidence. Passing synthetic inputs permit recorded rehearsal only.

    The real path still needs approved intake and host review through their own workflows.
    """
    _check(nomination, candidate.KIND)
    parse_time(now)
    pins = [reference("candidate", nomination)]
    checks: dict[str, dict[str, str]] = {}
    identity_digest = lock_digest = None
    expires_at = None
    synthetic = False

    def inspect(name: str, operation: Callable[[], Any]) -> bool:
        try:
            operation()
        except ContractError as error:
            checks[name] = {"status": "UNASSESSED" if error.code in _UNASSESSED else "DENIED", "reason": error.code}
            return False
        checks[name] = {"status": "CHECKED", "reason": "verified_offline"}
        return True

    if material is None:
        for name in ("acquisition", "capacity", "host", "license", "manifest", "qualification", "rights", "runtime"):
            checks[name] = {"status": "UNASSESSED", "reason": "evidence_missing"}
    else:
        _check(material.manifest, "model.manifest")
        _check(material.host, "metrics.host")
        _check(material.layout, "metrics.layout")
        pins.extend([reference("manifest", material.manifest), reference("host", material.host), reference("layout", material.layout)])
        parse_time(material.expires_at)
        expires_at = min(material.expires_at, material.host["payload"]["expires_at"])
        synthetic = (
            material.host["payload"]["synthetic"] and material.layout["payload"]["synthetic"]
            and nomination["payload"]["source"]["repository"].startswith("synthetic/")
            and material.manifest["envelope"]["subject"]["id"].startswith("synthetic:")
        )

        def lifetime() -> None:
            if nomination["envelope"]["created_at"] > now:
                raise ContractError("candidate_from_future")
            if expires_at <= now:
                raise ContractError("preflight_expired")
            if material.verifier.authority.store.epoch != policy_epoch:
                raise ContractError("stale_policy_epoch")

        inspect("lifetime", lifetime)
        inspect("budget", lambda: require_budget(material.engine))
        manifest_ok = inspect("manifest", lambda: material.verifier.manifest(material.manifest, material.attestation, now))
        inspect("license", lambda: _pin_candidate(nomination, material))
        if manifest_ok:
            pins.append(reference("attestation", material.attestation["record"]))
            qualified = inspect("qualification", lambda: _qualification(material, now))
            if qualified:
                record = material.qualification["record"]
                pins.append(reference("qualification", record))
                expires_at = min(expires_at, record["payload"]["expires_at"])
            may_use = inspect("rights", lambda: material.verifier.rights(material.manifest, material.rights, material.principal, now))
            if may_use:
                needed = material.verifier.required_rights(material.manifest)
                for key in sorted(needed):
                    decision = material.rights[key]
                    pins.append(reference("rights", decision))
                    expires_at = min(expires_at, decision["payload"]["expires_at"])

            def runtime() -> None:
                if material.expected.route != route:
                    raise ContractError("route_mismatch")
                _identity(material)
                pin = material.runtime_pin
                if pin is None:
                    if not synthetic:
                        raise ContractError("runtime_profile_missing")
                    return
                if (pin.family, pin.revision, pin.dependency_lock) != (
                    material.engine.backend, material.engine.revision, material.engine.dependencies,
                ):
                    raise ContractError("runtime_mismatch")
                profile = describe_build(nomination, material.manifest, material.attestation, pin, material.verifier, now=now)
                if profile["payload"]["context_tokens"] < material.engine.context_tokens:
                    raise ContractError("context_exceeded")
                pins.append(reference("build_profile", profile))

            if inspect("runtime", runtime):
                identity_digest = sha256(canonical(asdict(material.expected)))
                lock_digest = engine_digest(material.engine)
            if material.custody is not None and may_use:
                def acquisition() -> None:
                    nonlocal expires_at
                    for record in _verified_custody(material, material.custody, now):
                        pins.append(reference("custody", record))
                        expires_at = min(expires_at, record["payload"]["expires_at"])

                inspect("acquisition", acquisition)
        else:
            for name in ("qualification", "rights", "runtime"):
                checks[name] = {"status": "UNASSESSED", "reason": "manifest_unverified"}

        def capacity() -> None:
            report = _capacity(material, now, policy_epoch)
            pins.append(reference("capacity", report))

        inspect("capacity", capacity)
        if "acquisition" not in checks:
            checks["acquisition"] = (
                {"status": "CHECKED", "reason": "synthetic_rehearsal"} if synthetic and material.custody is None
                else {"status": "UNASSESSED", "reason": "acquisition_review_missing"}
            )
        checks["host"] = {"status": "CHECKED", "reason": "synthetic_rehearsal"} if synthetic else {
            "status": "UNASSESSED", "reason": "host_review_missing",
        }

    statuses = {check["status"] for check in checks.values()}
    state = "DENIED" if "DENIED" in statuses else "UNASSESSED" if "UNASSESSED" in statuses else "REHEARSAL_ONLY"
    return seal(
        kind=PREFLIGHT, subject_id=f"pilot:{route}", purpose="evidence",
        actor={"id": "producer:model-pilot", "role": "producer"}, policy_epoch=policy_epoch, created_at=now,
        inputs=pins, outcome="NO_DECISION", reasons=["offline_preflight"],
        invalidated_by=["candidate_changed", "runtime_changed", "host_changed", "rights_changed", "expired"],
        payload={
            "schema_version": "1.1.0" if material is not None else "1.0.0", "route": route, "status": state, "synthetic": synthetic,
            "authorizes_run": False, "checks": checks, "identity_digest": identity_digest,
            "engine_digest": lock_digest, "expires_at": expires_at,
        },
    )


def rehearse(assessment: Record, *, counted_by: Identity, count: int, reply: Reply, now: str) -> dict[str, Any]:
    """Compare recorded count/completion evidence. Return only fixed codes and numeric usage."""
    _check(assessment, PREFLIGHT)
    said, envelope = assessment["payload"], assessment["envelope"]
    if said["status"] != "REHEARSAL_ONLY" or not said["synthetic"]:
        return {"status": "REFUSED", "reason": "preflight_incomplete"}
    if not parse_time(envelope["created_at"]) <= parse_time(now) < parse_time(said["expires_at"]):
        return {"status": "REFUSED", "reason": "preflight_expired"}
    if said["identity_digest"] != sha256(canonical(asdict(counted_by))) or counted_by != reply.identity:
        return {"status": "REFUSED", "reason": "identity_changed"}
    if (
        any(type(n) is not int or n < 1 for n in (count, reply.input_tokens, reply.output_tokens))
        or count != reply.input_tokens or count + reply.output_tokens > counted_by.context_tokens
    ):
        return {"status": "REFUSED", "reason": "recorded_usage_invalid"}
    if reply.finish not in ("stop", "length") or reply.tool_calls:
        return {"status": "REFUSED", "reason": "unsupported_recorded_finish"}
    return {"status": "REHEARSED", "prompt_tokens": count, "output_tokens": reply.output_tokens}


def run_local() -> None:
    """Every real run has to enter through the separately approved gateway."""
    raise ContractError("local_execution_disabled")
