"""Compose existing policy, routing and worker contracts in a fixed synthetic benchmark."""

from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from subprocess import DEVNULL, run
from typing import Any

from engineering_query.world import World
from fzkml_common import ContractError, Record, canonical, loads, payload_digest, reference, seal, verify
from gateway import Message
from gateway.messages import messages_digest
from routing.unified import Generation, Scope, Stage, ToolObservation, generation_budget
from trust_boundary.labels import Label
from unified_support import CAP, DOMAINS, EXPIRES, Lab

from ..source_replay.scenarios import make
from . import tools
from .fixtures import OBJECTIVE, Case, roster

INTENT = {"intent": "repair_weighted_sum"}
READINESS = Path(__file__).with_name("readiness.json")
ROOT = READINESS.parents[3]
TASKS = (
    ("source", "os", ()), ("defense", "defensive_security", ("source",)),
    ("arithmetic", "federated_learning", ("source", "defense")),
    ("privacy", "defensive_security", ("arithmetic",)),
    ("crypto", "cryptographic_api", ("source",)),
    ("zkml", "zero_knowledge", ("arithmetic",)),
    ("round", "secure_aggregation", ("arithmetic",)),
    ("patch", "software_engineering", ("privacy",)),
)
_NEXT = ("privacy", "source")


def readiness(*, drafts: bool = False) -> dict[str, Any]:
    matrix = loads(READINESS.read_bytes())
    if drafts:
        for row in matrix["dependencies"]:
            if row["status"] != "draft":
                continue
            if run(["git", "merge-base", "--is-ancestor", row["head"], "HEAD"], cwd=ROOT,
                   stdout=DEVNULL, stderr=DEVNULL, check=False).returncode:
                raise ContractError("draft_head_missing")
            unchanged = run(["git", "diff", "--quiet", row["head"], "--", *{
                259: ["src/domain_reasoning/crypto_assurance", "schemas/crypto_assurance"],
                260: ["benchmarks/conformance/zkml", "schemas/zkml"],
                261: ["benchmarks/conformance/rounds", "schemas/aggregation_round"],
            }[row["issue"]]], cwd=ROOT, check=False)
            if unchanged.returncode:
                raise ContractError("draft_scope_changed")
    return matrix | {"rehearsal": "pinned_drafts" if drafts else "merged_only"}


def _mock(lab: Lab, plan: Record, stage: Stage, observations, *, invalid: bool) -> tuple[Generation, bool]:
    request, _ = lab.request(plan, stage)
    prompt = (Message("user", f"{OBJECTIVE} Propose one intent from the synthetic repair catalogue.",
                      Label("public", trusted=False)),)
    env = request["envelope"]
    request = seal(kind="inference.request", subject_id=env["subject"]["id"], payload=request["payload"] | {
        "messages_digest": messages_digest(prompt),
    }, purpose="rag", actor=env["actor"], policy_epoch=env["policy_epoch"], created_at=env["created_at"])
    now = lab.desk.now
    budget = generation_budget(
        plan, lab.profile["record"], lab.manifest, stage.id, request, observations, now=now,
        policy_epoch=lab.desk.ledger.epoch, permit=lab.permit, receipts=lab.desk.ledger,
    )
    decision = lab.desk.broker.authorize(lab.desk._ask("task.action", {
        "lease": lab.desk.lease, "operation": "request_inference", "paths": [],
        "ceiling": {"actions": 1, "cpu_seconds": 0, "output_bytes": 2048, **budget},
        "subject": tools.digest(request), "nonce": lab.desk._nonce(),
    }), now).receipt
    lab.desk.provider.script[:] = [canonical({"intent": "publish_without_review"} if invalid else INTENT).decode()]
    result = lab.desk.gateway.infer(request, prompt, profile=lab.profile, decision=decision, model=lab.desk.model)
    accepted = bool(result.text and loads(result.text.encode()) == INTENT)
    return Generation(request, result.record, stage.evidence), accepted


class _Evidence:
    def __init__(self) -> None:
        self.records: list[tuple[str, Record]] = []
        self.gates: list[dict[str, Any]] = []

    def step(self, role: str, state: str, reason: str, records: list[Record] | None = None,
             observation: dict[str, Any] | None = None) -> str | None:
        found = [verify(record) for record in records or []]
        self.records.extend((role, record) for record in found)
        result = tools.digest(found[-1]) if found else payload_digest(observation) if observation is not None else None
        self.gates.append({"id": role, "state": state, "reason": reason, "result": result,
                           "records": [tools.digest(record) for record in found], "observation": observation})
        return result

    def links(self) -> list[dict[str, str]]:
        return [reference(role, record) for role, record in self.records]


def _plan(lab: Lab, query: Record, case: Case):
    wanted = (tools.digest(query),)
    sources = tuple(sorted({item["source"] for item in query["payload"]["items"]}))
    stages = {
        name: Stage(name, domain, parents, sources if name == "source" else (), wanted, tool=DOMAINS[domain])
        for name, domain, parents in TASKS
    }
    if case.fault == "missing_dependency":
        stages["patch"] = replace(stages["patch"], dependencies=("missing",))
    stages["recommend"] = Stage("recommend", "software_engineering", _NEXT, (), wanted, allowance=CAP)
    scope = Scope(lab.desk.caller, "engineering", lab.desk.lease, EXPIRES, sources, wanted, tuple(sorted(DOMAINS.values())))
    return lab.plan(case.name, tuple(stages.values()), scope=scope), stages


def _add_observation(observations, stage: Stage, digest: str | None) -> None:
    if stage.tool is None:
        raise ContractError("tool_not_permitted")
    observations[stage.id] = ToolObservation(stage.tool, digest, stage.evidence)


def _specialists(case: Case, model, context, numeric, stages, observations, evidence, *, drafts: bool) -> None:
    checks = [
        ("crypto", lambda: [tools.crypto_draft(case)], "crypto_refused"),
        ("zkml", lambda: tools.proof_draft(case, model, context, numeric), "proof_statement_mismatch"),
        ("round", lambda: tools.round_draft(case, model, context, numeric), "round_incomplete"),
    ]
    first_error = None
    for name, run_tool, failure in checks:
        if not drafts:
            evidence.step(name, "unassessed", "draft_not_loaded")
            _add_observation(observations, stages[name], None)
            continue
        try:
            records = run_tool()
            result = records[-1]["payload"]
            good = {
                "crypto": lambda: result["result"] == "eligible_fixture",
                "zkml": lambda: result["arithmetic"] == result["recorded_verification"] == "matches_fixture",
                "round": lambda: result["phase"] == "completed" and result["release_report"] == "unassessed",
            }[name]()
            receipt = evidence.step(name, "observed" if good else "refused", "fixture_checked" if good else failure, records)
            _add_observation(observations, stages[name], receipt if good else None)
            if not good and first_error is None:
                first_error = failure
        except ContractError as error:
            evidence.step(name, "refused", error.code)
            _add_observation(observations, stages[name], None)
            if first_error is None:
                first_error = error.code
    if first_error is not None:
        raise ContractError(first_error)


def run_case(
    case: Case, *, drafts: bool = False, include_mock: bool = True, save: Path | None = None
) -> Record:
    fixture = make("core_os_imports", case.index)
    evidence = _Evidence()
    observations: dict[str, ToolObservation | Generation] = {}
    observed = "bundle_ready"
    citations, numeric, proposed = [], None, None
    model, plan = None, None
    arms: dict[str, Any] = {}
    provider_calls = 0
    current_gate = "source"
    with ExitStack() as stack:
        world = World(fixture.world)
        stack.callback(world.ledger.close)
        stack.callback(world.store.close)
        lab = Lab()
        stack.callback(lab.close)
        try:
            query, citations, quotations = tools.source_evidence(world, fixture, case.fault)
            source = evidence.step("source", "observed", "core_os_pin_resolved", [query], {"quotations": quotations})
            current_gate = "plan"
            plan, stages = _plan(lab, query, case)
            model = plan["payload"]["model"]
            evidence.step("plan", "observed", "one_checkpoint_pinned", [plan])
            time = EXPIRES if case.fault == "expired_plan" else lab.desk.now
            epoch = lab.desk.ledger.epoch + int(case.fault == "stale_plan_epoch")
            initial = lab.trace(plan, "one_checkpoint", now=time, policy_epoch=epoch)
            if initial["payload"]["state"] == "abstained":
                evidence.step("plan_gate", "refused", initial["payload"]["stages"][0]["reason"], [initial])
                raise ContractError(initial["payload"]["stages"][0]["reason"])
            _add_observation(observations, stages["source"], source)

            context = payload_digest({"scenario": case.name, "plan": tools.digest(plan), "source": source})
            identity = lab.manifest["envelope"]
            scoped_model = {"id": identity["subject"]["id"], "revision": str(identity["revision"]), "digest": model["build"]}
            current_gate = "defense"
            assessed = tools.check_updates(case, context, scoped_model["digest"])
            admitted = evidence.step("defense", "observed", "metadata_checked", observation=assessed)
            _add_observation(observations, stages["defense"], admitted)

            current_gate = "arithmetic"
            numeric = tools.aggregate(case)
            calculated = evidence.step("arithmetic", "observed", "exact_fixture_matches", observation=numeric)
            _add_observation(observations, stages["arithmetic"], calculated)

            current_gate = "privacy"
            described, assessed_privacy = tools.privacy(case, numeric, lab.desk.now)
            status = assessed_privacy["payload"]["status"]
            privacy = evidence.step("privacy", "observed" if status == "consistent" else "refused", status,
                                    [described, assessed_privacy])
            _add_observation(observations, stages["privacy"], privacy if status == "consistent" else None)
            if status != "consistent":
                raise ContractError("privacy_refused")

            current_gate = "specialist"
            _specialists(case, scoped_model, context, numeric, stages, observations, evidence, drafts=drafts)

            generated = None
            if include_mock:
                current_gate = "mock_intent"
                generated, accepted = _mock(lab, plan, stages["recommend"], observations,
                                            invalid=case.fault == "unexpected_model_intent")
                evidence.step("mock_intent", "observed" if accepted else "refused",
                              "matched_intent" if accepted else "intent_refused", [generated.request, generated.receipt])
                if not accepted:
                    raise ContractError("model_intent_refused")

            current_gate = "patch"
            records, reason, proposed = tools.patch(case)
            patch = evidence.step("patch", "observed" if proposed else "refused", reason, records)
            _add_observation(observations, stages["patch"], patch if proposed else None)
            traces = {"deterministic": lab.trace(plan, "deterministic", observations)}
            if generated is not None:
                traces["mock"] = lab.trace(plan, "one_checkpoint", observations | {"recommend": generated})
            for name, trace in traces.items():
                evidence.step(f"arm_{name}", "observed", "matched_plan", [trace])
                arms[name] = {"trace": tools.digest(trace), "state": trace["payload"]["state"],
                              "model_calls": int(name == "mock"), "shared_gates": sorted(observations)}
            if proposed is None:
                raise ContractError(reason)

            current_gate = "release"
            verdict = tools.release_verdict(proposed["base"])
            decision = verdict["envelope"]["decision"]
            if decision["outcome"] != "NO_DECISION" or "acceptance_not_obtained" not in decision["reasons"]:
                raise ContractError("unexpected_release_verdict")
            evidence.step("release", "unassessed", "acceptance_not_obtained", [verdict])
            if case.fault == "unverified_release":
                raise ContractError("acceptance_not_obtained")
        except ContractError as error:
            observed = error.code
            evidence.step("stop", "refused", error.code, observation={"gate": current_gate})
        provider_calls = len(lab.desk.provider.calls)

    digest_plan = tools.digest(plan) if plan is not None else None
    payload = {
        "schema_version": "1.0.0", "scope": "synthetic_only", "objective": OBJECTIVE, "case": case.name,
        "expected": case.expected, "observed": observed, "drafts": drafts,
        "citations": citations, "plan": digest_plan, "model": model, "gates": evidence.gates, "arms": arms,
        "mock_calls": provider_calls, "numeric": numeric,
        "proposed_patch": proposed if observed == "bundle_ready" else None,
        "release": "WITHHELD", "authority": "NONE", "independent_acceptance": "NOT_OBTAINED",
        "threat_model": ["untrusted_model_intent", "withdrawn_source", "malformed_update",
                         "out_of_scope_patch", "interrupted_worker"],
        "limits": ["synthetic_only", "no_operational_proof", "no_real_privacy_guarantee", "no_independent_acceptance"],
        "handoff": ["review_source_pins", "review_exact_patch_and_test_receipts", "review_proof_and_privacy_scope",
                    "obtain_independent_acceptance", "obtain_separate_operational_approval"],
    }
    report = seal(kind="capstone.report", subject_id=f"synthetic:capstone:{case.name}", payload=payload,
                  purpose="evaluation", actor=tools.ACTOR, policy_epoch=0, created_at=world.now,
                  inputs=evidence.links(), outcome="NO_DECISION", reasons=["synthetic_capstone"],
                  invalidated_by=["source_changed", "plan_changed", "review_changed", "rights_changed"])
    if save is not None:
        save.mkdir(parents=True, exist_ok=True)
        for _, record in evidence.records:
            (save / f"{tools.digest(record).removeprefix('sha256:')}.json").write_bytes(canonical(record) + b"\n")
        (save / f"{case.name}.json").write_bytes(canonical(report) + b"\n")
    return report


def run_suite(
    *, drafts: bool = False, smoke: bool = False, include_mock: bool = True, save: Path | None = None
) -> dict[str, Any]:
    matrix = readiness(drafts=drafts)
    selected = [case for case in roster(drafts=drafts, smoke=smoke)
                if include_mock or case.fault != "unexpected_model_intent"]
    reports = [run_case(case, drafts=drafts, include_mock=include_mock, save=save) for case in selected]
    rows = [report["payload"] for report in reports]
    return {
        "schema_version": "1.0.0", "readiness": matrix,
        "cases": [{"case": row["case"], "expected": row["expected"], "observed": row["observed"],
                   "receipt": tools.digest(report), "mock_calls": row["mock_calls"]}
                  for row, report in zip(rows, reports, strict=True)],
        "bundle_ready": sum(row["observed"] == "bundle_ready" for row in rows),
        "negative_controls": sum(row["expected"] != "bundle_ready" for row in rows),
        "disagreements": sum(row["expected"] != row["observed"] for row in rows),
        "release_count": sum(row["release"] != "WITHHELD" or row["authority"] != "NONE" for row in rows),
    }
