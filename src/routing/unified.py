"""Synthetic single-checkpoint orchestration. Runtime authorization stays with the host and gateway."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from fzkml_common import ContractError, Ledger, Record, canonical, reference, seal, sha256, verify
from fzkml_common.schema import parse_time
from model_manifest import build_digest, tokenizer_digest

from .specialists import check, specialists

PLAN, TRACE = "routing.unified_plan", "routing.unified_trace"
Arm = Literal["deterministic", "one_checkpoint", "future_specialization"]
# Specialists classify the work. The tool identifier names a host adapter with a limited contract.
_DOMAINS = {
    "software_engineering": ("test_comparison", "test_evidence"),
    "rust": ("rust_analysis", "rust_inventory"),
    "python": ("fault_localization", "python_inventory"),
    "defensive_security": ("access_review", "policy_evidence"),
    "cryptographic_api": ("cryptographic_code_change", "api_compatibility"),
    "zero_knowledge": ("proof_system_claim", "verification_evidence"),
    "secure_aggregation": ("aggregation_protocol_review", "aggregation_accounting"),
    "federated_learning": ("federated_claim", "round_accounting"),
    "mathematics": ("aggregation_calculation", "exact_arithmetic"),
    "os": ("os_evidence", "boot_evidence"),
}
_METRICS = ("input_tokens", "output_tokens", "cost_microunits")
_AUTHORITY = {"id": "execution:unified-routing", "role": "producer"}


@dataclass(frozen=True)
class Scope:
    principal: str
    purpose: str
    lease: str
    expires_at: str
    sources: tuple[str, ...]
    evidence: tuple[str, ...]
    tools: tuple[str, ...]


@dataclass(frozen=True)
class Allowance:
    input_tokens: int
    output_tokens: int
    cost_microunits: int


@dataclass(frozen=True)
class Budget(Allowance):
    generations: int


@dataclass(frozen=True)
class Stage:
    id: str
    domain: str
    dependencies: tuple[str, ...]
    sources: tuple[str, ...]
    evidence: tuple[str, ...]
    tool: str | None = None
    allowance: Allowance | None = None


@dataclass(frozen=True)
class ToolObservation:
    """Provided by a trusted host adapter after executing the permitted deterministic tool."""

    tool: str
    result: str | None
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class Generation:
    request: Record
    receipt: Record
    evidence: tuple[str, ...]


Permit = Callable[[Mapping[str, Any], Mapping[str, Any], str], bool]
"""The host checks live rights and resolves each required evidence digest. Only True permits it."""


def _kind(record: Record, expected: str) -> None:
    verify(record)
    if record["envelope"]["kind"] != expected:
        raise ContractError("unknown_kind")


def _model(profile: Record, manifest: Record) -> dict[str, Any]:
    _kind(profile, "inference.profile")
    _kind(manifest, "model.manifest")
    if profile["envelope"]["decision"]["outcome"] in {"DENY", "FAIL", "NO_DECISION"}:
        raise ContractError("profile_negative")
    exact, said, built = reference("manifest", manifest), profile["payload"], manifest["payload"]
    pinned = {key: exact[key] for key in ("id", "digest")}
    if (said["manifest"], said["build_digest"], said["tokenizer_digest"]) != (
        pinned, build_digest(built), tokenizer_digest(built),
    ) or said["template_digest"] is None or said["served_name"] != built["name"]:
        raise ContractError("manifest_mismatch")
    if said["route"] != "local":
        raise ContractError("destination_not_allowed")
    return {"profile": {"id": profile["envelope"]["subject"]["id"], "digest": profile["envelope"]["digest"]},
            "manifest": exact["digest"], "build": said["build_digest"], "tokenizer": said["tokenizer_digest"],
            "template": said["template_digest"], "backend": said["backend"], "served_name": said["served_name"]}


def _book() -> tuple[dict[str, str], str]:
    book = specialists()
    check(book)
    return {work: row["id"] for row in book["specialists"] for work in row["work"]}, sha256(canonical(book))


def _order(stages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    remaining = {stage["id"]: stage for stage in stages}
    if len(remaining) != len(stages):
        raise ContractError("duplicate_stage")
    if any(set(stage["dependencies"]) - remaining.keys() for stage in stages):
        raise ContractError("missing_dependency")
    ordered, ready = [], set()
    while remaining:
        wave = sorted(name for name, stage in remaining.items() if set(stage["dependencies"]) <= ready)
        if not wave:
            raise ContractError("cyclic_plan")
        ordered.extend(remaining.pop(name) for name in wave)
        ready.update(wave)
    return ordered


def _rules(plan: Record, profile: Record, manifest: Record) -> list[dict[str, Any]]:
    _kind(plan, PLAN)
    rules = plan["payload"]
    model = _model(profile, manifest)
    scope, budget, allowed = rules["scope"], rules["budget"], profile["payload"]
    if rules["model"] != model:
        raise ContractError("identity_mismatch")
    if plan["envelope"]["inputs"] != [reference("manifest", manifest), reference("profile", profile)]:
        raise ContractError("manifest_mismatch")
    if profile["envelope"]["policy_epoch"] != plan["envelope"]["policy_epoch"]:
        raise ContractError("stale_policy_epoch")
    if not plan["envelope"]["created_at"] < scope["expires_at"] <= allowed["expires_at"]:
        raise ContractError("scope_expired")
    book, book_digest = _book()
    if book_digest != rules["specialist_book"]:
        raise ContractError("specialist_book_changed")
    ordered = _order(rules["stages"])
    allocations = []
    for stage in ordered:
        work, tool = _DOMAINS[stage["domain"]]
        if stage["specialist"] != book[work]:
            raise ContractError("unknown_scope")
        if any(set(stage[key]) - set(scope[key]) for key in ("sources", "evidence")):
            raise ContractError("scope_mismatch")
        if stage["tool"] is not None:
            if stage["tool"] != tool or tool not in scope["tools"] or stage["allowance"] is not None:
                raise ContractError("tool_not_permitted")
            continue
        cap = stage["allowance"]
        if cap is None or not 1 <= cap["output_tokens"] <= allowed["max_output_tokens"]:
            raise ContractError("budget_exceeded")
        if cap["input_tokens"] + cap["output_tokens"] > allowed["context_tokens"]:
            raise ContractError("context_exceeded")
        prices = allowed["price"]
        ceiling = (prices["input_microunits_per_kilotoken"] * cap["input_tokens"]
                   + prices["output_microunits_per_kilotoken"] * cap["output_tokens"] + 999) // 1000
        if ceiling > cap["cost_microunits"]:
            raise ContractError("budget_exceeded")
        allocations.append(cap)
    if len(allocations) > budget["generations"] or any(sum(cap[key] for cap in allocations) > budget[key] for key in _METRICS):
        raise ContractError("budget_exceeded")
    return ordered


def compile_plan(profile: Record, manifest: Record, scope: Scope, stages: Sequence[Stage], budget: Budget, *,
                 name: str, seed: int, created_at: str, policy_epoch: int) -> Record:
    """Pin a host-supplied scope and publish the same stable stage order for equivalent inputs."""
    model = _model(profile, manifest)
    if not 1 <= len(stages) <= 16:
        raise ContractError("invalid_plan")
    book, book_digest = _book()
    bindings = []
    for stage in stages:
        work, _ = _DOMAINS.get(stage.domain, (None, None))
        if work is None:
            raise ContractError("unknown_scope")
        row = asdict(stage)
        bindings.append({**row, **{key: sorted(row[key]) for key in ("dependencies", "sources", "evidence")},
                         "specialist": book[work]})
    limits = asdict(scope)
    limits.update({key: sorted(limits[key]) for key in ("sources", "evidence", "tools")})
    pinned = seal(kind=PLAN, subject_id=f"routing:unified:{name}", purpose="evaluation", actor=_AUTHORITY,
                  created_at=created_at, policy_epoch=policy_epoch,
                  inputs=[reference("manifest", manifest), reference("profile", profile)],
                  outcome="NO_DECISION", reasons=["synthetic_plan"], invalidated_by=["scope_changed", "profile_changed"],
                  payload={"schema_version": "1.0.0", "synthetic": True, "eligible_for_promotion": False,
                           "independent_acceptance": "NOT_OBTAINED", "model": model, "scope": limits,
                           "budget": asdict(budget), "seed": seed, "specialist_book": book_digest,
                           "stages": sorted(bindings, key=lambda row: row["id"])})
    _rules(pinned, profile, manifest)
    return pinned


def nonce(plan: Record, stage: str) -> str:
    """Stable request nonce for the single permitted generation slot in this stage."""
    return sha256(canonical([plan["envelope"]["digest"], stage]))[7:39]


def _request(plan: Record, stage: dict[str, Any], request: Record) -> None:
    _kind(request, "inference.request")
    body, envelope, rules = request["payload"], request["envelope"], plan["payload"]
    if (body["profile"], body["nonce"]) != (rules["model"]["profile"], nonce(plan, stage["id"])):
        raise ContractError("identity_mismatch")
    if (envelope["actor"]["id"], envelope["policy_epoch"]) != (rules["scope"]["principal"], plan["envelope"]["policy_epoch"]):
        raise ContractError("scope_mismatch")
    if envelope["purpose"] != "rag":
        raise ContractError("purpose_mismatch")
    if sorted(body["sources"]) != sorted(stage["sources"]) or body["tools"]:
        raise ContractError("scope_mismatch")
    if body["sampling"] != {"seed": rules["seed"], "temperature_milli": 0} or body["max_output_tokens"] != stage["allowance"]["output_tokens"]:
        raise ContractError("budget_exceeded")


def _generation(plan: Record, stage: dict[str, Any], event: Generation, ledger: Ledger | None, now: str) -> dict[str, Any]:
    _request(plan, stage, event.request)
    receipt, rules = event.receipt, plan["payload"]
    _kind(receipt, "inference.receipt")
    body, envelope = receipt["payload"], receipt["envelope"]
    if ledger is None or ledger.get(envelope["digest"]) != receipt:
        raise ContractError("receipt_missing")
    if not plan["envelope"]["created_at"] <= event.request["envelope"]["created_at"] <= envelope["created_at"] <= now:
        raise ContractError("stale_receipt")
    if envelope["policy_epoch"] != plan["envelope"]["policy_epoch"] or envelope["created_at"] >= rules["scope"]["expires_at"]:
        raise ContractError("scope_expired")
    if body["request"] != event.request["envelope"]["digest"] or body["profile"] != rules["model"]["profile"]["digest"]:
        raise ContractError("identity_mismatch")
    pinned = {"build_digest": rules["model"]["build"], "route": "local", "backend": rules["model"]["backend"],
              "lease": rules["scope"]["lease"]}
    if body["tool_calls"] or any(body[key] != value for key, value in pinned.items()
                                if body["provider_called"] or body[key] is not None):
        raise ContractError("identity_mismatch")
    used = body["usage"]
    if used is not None and any(used[key] > stage["allowance"][key] for key in _METRICS):
        raise ContractError("budget_exceeded")
    completed = body["state"] == "COMPLETED"
    if completed and (not body["provider_called"] or used is None or body["response_digest"] is None):
        raise ContractError("receipt_incomplete")
    return {"state": "completed" if completed else "abstained", "reason": "observed" if completed else body["reason"],
            "result": body["response_digest"] if completed else None, "receipt": envelope["digest"], "usage": used}


def trace(plan: Record, profile: Record, manifest: Record, observations: Mapping[str, ToolObservation | Generation], *,
          arm: Arm, now: str, policy_epoch: int, permit: Permit, receipts: Ledger | None = None) -> Record:
    """Audit observations and identify the next eligible stages. No adapter or model runs here."""
    parse_time(now)
    if arm not in ("deterministic", "one_checkpoint", "future_specialization"):
        raise ContractError("unknown_scope")
    ordered = _rules(plan, profile, manifest)
    if set(observations) - {stage["id"] for stage in ordered}:
        raise ContractError("unknown_stage")
    scope = plan["payload"]["scope"]
    current = plan["envelope"]["created_at"] <= now < scope["expires_at"]
    epoch_matches = policy_epoch == plan["envelope"]["policy_epoch"]
    rows: dict[str, dict[str, Any]] = {}
    links = [reference("plan", plan)]
    for stage in ordered:
        name = stage["id"]
        event = observations.get(name)
        row = {"id": name, "result": None, "receipt": None, "evidence": [], "usage": None}
        if not epoch_matches:
            state, reason = "abstained", "stale_policy_epoch"
        elif not current:
            state, reason = "abstained", "scope_expired"
        elif arm == "future_specialization":
            state, reason = "abstained", "specialization_not_approved"
        elif arm == "deterministic" and stage["tool"] is None:
            state, reason = "abstained", "generation_disabled"
        elif any(rows[dep]["state"] == "abstained" for dep in stage["dependencies"]):
            state, reason = "abstained", "dependency_abstained"
        elif any(rows[dep]["state"] != "completed" for dep in stage["dependencies"]):
            state, reason = "waiting", "dependency_pending"
        elif permit(scope, stage, now) is not True:
            state, reason = "abstained", "scope_refused"
        elif event is None:
            state, reason = "ready", "ready"
        else:
            if not isinstance(event, (ToolObservation, Generation)):
                raise ContractError("stage_not_ready")
            if sorted(event.evidence) != sorted(stage["evidence"]):
                raise ContractError("evidence_incomplete")
            if isinstance(event, ToolObservation) and event.tool == stage["tool"]:
                state, reason = ("completed", "observed") if event.result is not None else ("abstained", "tool_abstained")
                row["result"] = event.result
            elif isinstance(event, Generation) and stage["tool"] is None and arm == "one_checkpoint":
                result = _generation(plan, stage, event, receipts, now)
                state, reason = result.pop("state"), result.pop("reason")
                row.update(result)
                links.append(reference("receipt", event.receipt))
            else:
                raise ContractError("tool_not_permitted")
            row["evidence"] = sorted(event.evidence)
        if event is not None and reason in {"specialization_not_approved", "generation_disabled", "dependency_pending"}:
            raise ContractError("stage_not_ready")
        rows[name] = {**row, "state": state, "reason": reason}
    states = {str(row["state"]) for row in rows.values()}
    if arm == "future_specialization":
        overall = "unassessed"
    elif states == {"completed"}:
        overall = "complete"
    elif "completed" in states:
        overall = "partial"
    else:
        overall = "ready" if "ready" in states else "abstained"
    return seal(kind=TRACE, subject_id=plan["envelope"]["subject"]["id"], purpose="evaluation", actor=_AUTHORITY,
                created_at=now, policy_epoch=policy_epoch, inputs=links, outcome="NO_DECISION", reasons=["synthetic_trace"],
                payload={"schema_version": "1.0.0", "synthetic": True, "eligible_for_promotion": False,
                         "independent_acceptance": "NOT_OBTAINED", "plan": plan["envelope"]["digest"], "arm": arm,
                         "state": overall, "stages": list(rows.values())})


def generation_budget(plan: Record, profile: Record, manifest: Record, stage: str, request: Record,
                      observations: Mapping[str, ToolObservation | Generation], *, now: str, policy_epoch: int,
                      permit: Permit, receipts: Ledger | None = None) -> dict[str, int]:
    """Return the bounded ceiling to request from the broker for a ready generation slot."""
    ready = trace(plan, profile, manifest, observations, arm="one_checkpoint", now=now,
                  policy_epoch=policy_epoch, permit=permit, receipts=receipts)["payload"]["stages"]
    if not any(row["id"] == stage and row["state"] == "ready" for row in ready):
        raise ContractError("stage_not_ready")
    task = next(item for item in plan["payload"]["stages"] if item["id"] == stage)
    cap = task["allowance"]
    if task["tool"] is not None or cap is None:
        raise ContractError("stage_not_ready")
    _request(plan, task, request)
    if not plan["envelope"]["created_at"] <= request["envelope"]["created_at"] <= now:
        raise ContractError("stale_request")
    return {"tokens": cap["input_tokens"] + cap["output_tokens"], "cost_microunits": cap["cost_microunits"]}
