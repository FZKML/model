"""Sealed synthetic relations and their ordered verifier statements."""

from collections.abc import Mapping, Sequence
from math import prod
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify

from .reference import evaluate_payload, layout

ACTOR = {"id": "tool:zkml-conformance", "role": "producer"}
CASE = "check_statement"
PUBLIC_LAYOUT = ("relation_digest_bytes", "weight_commitment_bytes", "offset_outputs")
M5_NUMERIC = {
    "scale": 1, "rounding": "nearest_ties_even", "overflow": "reject",
    "input_bound": 2, "weight_bound": 4, "product_bound": 32, "accumulator_bound": 64, "output_bound": 64,
}
CORE_REVISION = "be58dabcccb14a24127929b767bc0741550e29b1"
CORE_REFERENCES = [
    {"path": "crates/fzkml-core/src/model_workloads.rs",
     "digest": "sha256:2fb408b6f9b72371eb40e6b4907d3466f4483d1558cf03d0a2dbcc2ec2f15c21"},
    {"path": "specs/numeric-contract-v1.json",
     "digest": "sha256:87d097bb7c7af37def94289290fb53e996fc63094144150bc4b1e7112a8b50c0"},
    {"path": "specs/vectors/pilot-a1/manifest.json",
     "digest": "sha256:ef1189cf075202ba0f928aa25e261dae7b57ed3cb57f309fc7ee4fe476ebfa8f"},
]


def checked_relation(record: Record) -> Record:
    envelope, payload = verify(record)["envelope"], record["payload"]
    if (envelope["kind"], envelope["purpose"]) != ("zkml.relation", "synthetic_test"):
        raise ContractError("wrong_relation_scope")
    shapes, output_shape = layout(payload["operation"], payload["dimensions"])
    if shapes != payload["witness_shapes"] or output_shape != payload["output_shape"]:
        raise ContractError("relation_shape_mismatch")
    if len(payload["outputs"]) != prod(output_shape):
        raise ContractError("relation_shape_mismatch")
    if any(abs(value) > payload["numeric"]["output_bound"] for value in payload["outputs"]):
        raise ContractError("output_overflow")
    if list(PUBLIC_LAYOUT) != payload["public_input_layout"]:
        raise ContractError("wrong_public_input_layout")
    model_claim = payload["operation"] in ("quantized_linear", "m5_inference")
    if payload["claim"] != ("named_model_evaluation" if model_claim else "named_bounded_arithmetic"):
        raise ContractError("unsupported_relation_claim")
    if parse_time(payload["key"]["expires_at"]) <= parse_time(envelope["created_at"]):
        raise ContractError("expired_verification_key")
    if payload["operation"] == "m5_inference":
        if payload["numeric"] != M5_NUMERIC:
            raise ContractError("incompatible_numeric_contract")
        if payload["core_revision"] != CORE_REVISION or CORE_REFERENCES[0] not in payload["core_sources"]:
            raise ContractError("unrecognized_core_workload")
    if len({source["path"] for source in payload["core_sources"]}) != len(payload["core_sources"]):
        raise ContractError("duplicate_source_path")
    return record


def seal_relation(payload: dict[str, Any], *, subject_id: str, policy_epoch: int, at: str) -> Record:
    return checked_relation(seal(
        kind="zkml.relation", subject_id=subject_id, payload=payload, purpose="synthetic_test",
        actor=ACTOR, policy_epoch=policy_epoch, created_at=at, outcome="NO_DECISION",
        invalidated_by=["relation_changed", "key_changed", "round_changed", "policy_changed"],
    ))


def evaluate(relation: Record, witness: Mapping[str, Sequence[int]]) -> list[int]:
    """Evaluate the numerical statement using only synthetic, in-memory inputs."""
    return evaluate_payload(checked_relation(relation)["payload"], witness)


def public_inputs(relation: Record) -> list[str]:
    """Frame the statement for receipt replay. These are synthetic inputs, not Core wire bytes."""
    payload = checked_relation(relation)["payload"]
    relation_bytes = bytes.fromhex(relation["envelope"]["digest"].removeprefix("sha256:"))
    commitment_bytes = bytes.fromhex(payload["model"]["weight_commitment"].removeprefix("sha256:"))
    bound = payload["numeric"]["output_bound"]
    return [str(value) for value in (*relation_bytes, *commitment_bytes, *(x + bound for x in payload["outputs"]))]


def suite_for(relation: Record) -> Record:
    values = public_inputs(relation)
    envelope, payload = relation["envelope"], relation["payload"]
    numeric = payload["numeric"]
    return seal(
        kind="conformance.suite", subject_id=f"{envelope['subject']['id']}#zkml-suite",
        purpose="synthetic_test", actor=ACTOR, policy_epoch=envelope["policy_epoch"],
        created_at=envelope["created_at"], inputs=[reference("relation", relation)],
        payload={
            "schema_version": "1.1.0",
            "contract": {
                "id": "synthetic-zkml-statement", "version": "1.0.0", "digest": envelope["digest"],
                "scale": numeric["scale"], "rounding": numeric["rounding"], "overflow": numeric["overflow"],
                "encoding": {"length": 64 + 4 * len(payload["outputs"]), "tag": "zkml-fixture-v1", "byte_order": "little"},
                # A fixture carrier for decimal values. The recorded verifier performs no field operations.
                "field_modulus": "21888242871839275222246405745257275088548364400416034343698204186575808495617",
                "public_inputs": payload["public_input_layout"],
            },
            "suppliers": [{"id": ACTOR["id"], "kind": "hand_calculation", "revision": "1", "digest": None}],
            "cases": [{
                "id": CASE, "class": "representative", "operation": "verify", "input": [], "mandatory": True,
                "expected": [{"supplier": ACTOR["id"], "outcome": {"state": "value", "value": values}}],
                "derivation": "Digest bytes, commitment bytes and each declared output plus its bound.",
            }],
            "limitations": ["Synthetic statement framing and receipt replay only."],
        },
    )
