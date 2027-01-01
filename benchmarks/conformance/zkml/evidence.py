"""Match synthetic receipts and cost evidence under an explicit caller pin."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from fzkml_common import ContractError, Record, parse_time, reference, seal, sha256, verify

from ..cost import verification_cost
from ..grade import seal_report
from .reference import evaluate_payload
from .relations import ACTOR, CASE, checked_relation, suite_for


@dataclass(frozen=True)
class ReceiptPin:
    """Expected identities supplied by the rehearsal, outside the offered run."""

    relation: str
    run: str
    artifact: str
    policy_epoch: int


@dataclass(frozen=True)
class CostRecording:
    """Scripted cost values. The named artifact and timing scope are also pinned in the report."""

    artifact: bytes
    environment: bytes
    timing_protocol: bytes
    verifier_samples_ns: Sequence[int]
    constraint_count: int | None = None
    setup_ns: int | None = None
    prover_ns: int | None = None
    plain_inference_ns: int | None = None
    peak_bytes: int | None = None
    max_quantization_error: Fraction | None = None


def _current(relation: Record, at: str, epoch: int) -> None:
    envelope, payload = relation["envelope"], relation["payload"]
    now = parse_time(at)
    if type(epoch) is not int or epoch != envelope["policy_epoch"]:
        raise ContractError("stale_policy_epoch")
    if parse_time(envelope["created_at"]) > now:
        raise ContractError("evidence_from_future")
    if parse_time(payload["key"]["expires_at"]) <= now:
        raise ContractError("expired_verification_key")


def _grade(relation: Record, run: Record, pin: ReceiptPin, *, at: str, epoch: int) -> tuple[Record, Record]:
    envelope, payload = verify(run)["envelope"], run["payload"]
    if (envelope["kind"], envelope["purpose"]) != ("conformance.run", "synthetic_test"):
        raise ContractError("wrong_receipt_scope")
    if envelope["policy_epoch"] != epoch or type(pin.policy_epoch) is not int or pin.policy_epoch != epoch:
        raise ContractError("stale_policy_epoch")
    if parse_time(envelope["created_at"]) < parse_time(relation["envelope"]["created_at"]):
        raise ContractError("stale_receipt")
    if (pin.relation != relation["envelope"]["digest"] or pin.run != envelope["digest"]
            or reference("relation", relation) not in envelope["inputs"]):
        raise ContractError("unrecognized_receipt")
    artifacts = [entry["digest"] for entry in envelope["inputs"] if entry["role"] == "proof_artifact"]
    if artifacts != [pin.artifact]:
        raise ContractError("artifact_identity_mismatch")
    key = relation["payload"]["key"]
    if payload["relation"] != relation["payload"]["circuit"]["digest"] or payload["key"] != key["digest"]:
        raise ContractError("stale_relation_or_key")
    for receipt in payload["receipts"]:
        expires_at = receipt["expires_at"]
        if (receipt["revision"] != payload["implementation"]["revision"]
                or receipt["contract"] != payload["contract"]["digest"]
                or receipt["relation"] != payload["relation"] or receipt["key"] != payload["key"]):
            raise ContractError("stale_receipt")
        if receipt["verifier"] != key["verifier"]:
            raise ContractError("wrong_verifier")
        if (expires_at is None or parse_time(expires_at) <= parse_time(at)
                or parse_time(expires_at) > parse_time(key["expires_at"])):
            raise ContractError("expired_or_unbounded_receipt")
    suite = suite_for(relation)
    report = seal_report(suite, run, actor=ACTOR, created_at=at)
    if payload["suite"] != report["payload"]["suite"] or payload["contract"] != suite["payload"]["contract"]:
        raise ContractError("incompatible_statement_contract")
    return suite, report


def assess(
    relation: Record, *, at: str, epoch: int, witness: Mapping[str, Sequence[int]] | None = None,
    run: Record | None = None, pin: ReceiptPin | None = None,
) -> Record:
    checked_relation(relation)
    _current(relation, at, epoch)
    if (run is None) != (pin is None):
        raise ContractError("receipt_pin_required")
    payload = relation["payload"]
    numeric = "not_run"
    if witness is not None:
        numeric = "matches_fixture" if evaluate_payload(payload, witness) == payload["outputs"] else "disagrees"
    proof = "not_run"
    inputs = [reference("relation", relation)]
    if run is not None and pin is not None:
        _, report = _grade(relation, run, pin, at=at, epoch=epoch)
        axis = next(item for item in report["payload"]["axes"] if item["axis"] == "proof_verification")
        proof = {"agrees": "matches_fixture", "disagrees": "disagrees"}.get(axis["status"], "not_run")
        inputs.append(reference("report", report))
    return seal(
        kind="zkml.assessment", subject_id=f"{relation['envelope']['subject']['id']}#zkml-assessment",
        purpose="synthetic_test", actor=ACTOR, policy_epoch=epoch, created_at=at, inputs=inputs,
        payload={
            "schema_version": "1.0.0", "relation": relation["envelope"]["digest"], "round_id": payload["round_id"],
            "arithmetic": numeric, "recorded_verification": proof, "proof_validity": "NOT_ASSESSED",
            "model_quality": "NOT_ASSESSED", "implementation_correctness": "NOT_ASSESSED",
            "privacy": "NOT_ASSESSED", "independent_review": "NOT_OBTAINED",
        },
        outcome="FAIL" if "disagrees" in (numeric, proof) else "NO_DECISION",
        reasons=[f"arithmetic_{numeric}", f"recorded_verification_{proof}"],
        invalidated_by=["relation_changed", "key_changed", "round_changed", "policy_changed"],
    )


def proof_cost(
    relation: Record, *, at: str, epoch: int, recording: CostRecording | None = None,
    run: Record | None = None, pin: ReceiptPin | None = None,
) -> Record:
    checked_relation(relation)
    _current(relation, at, epoch)
    if (recording is None) != (run is None) or (run is None) != (pin is None):
        raise ContractError("cost_scope_incomplete")
    system = relation["payload"]["circuit"]["system"]
    inputs = [reference("relation", relation)]
    payload = {
        "schema_version": "1.0.0", "relation": relation["envelope"]["digest"], "system": system,
        "mode": "unmeasured_plan", "workload": None, "independent_review": "NOT_OBTAINED",
        "metrics": dict.fromkeys((
            "constraint_count", "setup_ns", "prover_ns", "plain_inference_ns", "peak_bytes",
            "proof_bytes", "verifier_p50_ns", "verifier_p95_ns", "max_quantization_error",
        )) | {"verifier_samples_ns": []},
    }
    if recording is not None and run is not None and pin is not None:
        suite, report = _grade(relation, run, pin, at=at, epoch=epoch)
        if type(recording.artifact) is not bytes or sha256(recording.artifact) != pin.artifact:
            raise ContractError("artifact_identity_mismatch")
        timing = verification_cost(
            suite, run, CASE, system=system, artifact=recording.artifact, environment=recording.environment,
            timing_protocol=recording.timing_protocol, samples_ns=recording.verifier_samples_ns, at=at,
        )
        error = recording.max_quantization_error
        if error is not None and (not isinstance(error, Fraction) or error < 0):
            raise ContractError("invalid_quantization_error")
        payload.update(mode="synthetic_recording", workload=timing["workload"])
        payload["metrics"] = {
            "constraint_count": recording.constraint_count, "setup_ns": recording.setup_ns,
            "prover_ns": recording.prover_ns, "plain_inference_ns": recording.plain_inference_ns,
            "peak_bytes": recording.peak_bytes, "proof_bytes": len(recording.artifact),
            "verifier_p50_ns": timing["p50_ns"], "verifier_p95_ns": timing["p95_ns"],
            "verifier_samples_ns": timing["samples_ns"],
            "max_quantization_error": {"numerator": error.numerator, "denominator": error.denominator}
            if error is not None else None,
        }
        inputs.extend((reference("run", run), reference("report", report)))
    return seal(
        kind="zkml.cost", subject_id=f"{relation['envelope']['subject']['id']}#zkml-cost",
        purpose="synthetic_test", actor=ACTOR, policy_epoch=epoch, created_at=at, inputs=inputs,
        payload=payload, outcome="NO_DECISION", reasons=["synthetic_cost_only"],
        invalidated_by=["relation_changed", "key_changed", "policy_changed", "workload_changed"],
    )
