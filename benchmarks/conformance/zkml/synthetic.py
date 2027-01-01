"""Run 24 reproducible public practice fixtures without a proof runtime."""

import argparse
import resource
import sys
from copy import deepcopy
from fractions import Fraction
from time import perf_counter_ns

from fzkml_common import Record, canonical, payload_digest, reference, seal, sha256

from .evidence import ReceiptPin, assess, proof_cost
from .reference import layout, quantize
from .relations import (
    CASE, CORE_REFERENCES, CORE_REVISION, M5_NUMERIC, PUBLIC_LAYOUT, public_inputs, seal_relation, suite_for,
)

AT = "2026-01-02T00:00:00Z"
EXPIRES = "2026-02-01T00:00:00Z"
EPOCH = 2
ARTIFACT = b"synthetic verifier receipt replay fixture"
RECORDER = {"id": "tool:zkml-synthetic-recorder", "role": "producer"}

# Inputs and independently hand-calculated outputs, grouped by the operation under test.
# The linear cases at scale 4 include signed half steps with both even and odd neighbors.
CASES = {
    "quantized_linear": [
        ([1, 1], {"features": [1], "weights": [2], "bias": [0]}, [0]),
        ([1, 1], {"features": [-1], "weights": [2], "bias": [0]}, [0]),
        ([1, 1], {"features": [3], "weights": [2], "bias": [0]}, [2]),
        ([1, 1], {"features": [-3], "weights": [2], "bias": [0]}, [-2]),
        ([2, 2], {"features": [4, -2], "weights": [2, 4, -4, 2], "bias": [1, 5]}, [1, 0]),
        ([1, 2], {"features": [1, 2], "weights": [2, 2], "bias": [1]}, [2]),
    ],
    "tensor_add": [
        ([2], {"left": [1, 4], "right": [0, -3]}, [1, 1]),
        ([1, 2], {"left": [1, 1], "right": [-1, -2]}, [0, -1]),
        ([2, 2], {"left": [1, 2, 3, 4], "right": [4, 3, 2, 1]}, [5, 5, 5, 5]),
        ([2, 1], {"left": [32, -32], "right": [32, -32]}, [64, -64]),
        ([1, 1, 2], {"left": [0, 0], "right": [0, 0]}, [0, 0]),
        ([1], {"left": [-16], "right": [-16]}, [-32]),
    ],
    "bounded_sum": [
        ([1], {"values": [0]}, [0]),
        ([2], {"values": [32, 32]}, [64]),
        ([2], {"values": [-32, -32]}, [-64]),
        ([3], {"values": [32, -32, 5]}, [5]),
        ([4], {"values": [2, 4, 6, 8]}, [20]),
        ([5], {"values": [-10, -5, 0, 5, 10]}, [0]),
    ],
    "m5_inference": [
        ([2], {"weights": [1, 1, -2, 1], "features": [2]}, [-2]),
        ([2], {"weights": [4, 4, 4, 4], "features": [2]}, [64]),
        ([2], {"weights": [-4, -4, -4, -4], "features": [-2]}, [-64]),
        ([2], {"weights": [4, 4, 4, 4], "features": [-2]}, [0]),
        ([2], {"weights": [-1, 4, 4, 1], "features": [-1]}, [4]),
        ([2], {"weights": [-4, 4, -4, 4], "features": [0]}, [0]),
    ],
}


def fixture(operation: str, index: int) -> tuple[Record, dict[str, list[int]]]:
    dimensions, witness, outputs = deepcopy(CASES[operation][index])
    witness_shapes, output_shape = layout(operation, dimensions)
    name = f"synthetic:{operation}-{index}"
    numeric = M5_NUMERIC.copy() if operation == "m5_inference" else {
        "scale": 4, "rounding": "nearest_ties_even", "overflow": "reject", "input_bound": 32,
        "weight_bound": 32, "product_bound": 1024, "accumulator_bound": 8192, "output_bound": 64,
    }
    return seal_relation({
        "schema_version": "1.0.0", "mode": "synthetic_only",
        "model": {
            "id": name, "revision": "1", "digest": sha256(f"{name}-model".encode()),
            "weight_commitment": sha256(f"{name}-commitment-placeholder".encode()),
        },
        "circuit": {
            "revision": "1", "digest": sha256(f"{name}-circuit".encode()), "system": "synthetic",
            "assumptions": ["bounded_inputs", "exact_integer_arithmetic", "recorded_verifier_only"],
        },
        "key": {"digest": sha256(f"{name}-key".encode()), "verifier": "synthetic:zkml-verifier-v1", "expires_at": EXPIRES},
        "round_id": "synthetic:round-1", "operation": operation,
        "claim": "named_model_evaluation" if operation in ("quantized_linear", "m5_inference") else "named_bounded_arithmetic",
        "dimensions": dimensions, "output_shape": output_shape, "witness_shapes": witness_shapes,
        "numeric": numeric, "public_input_layout": list(PUBLIC_LAYOUT), "outputs": outputs,
        "core_revision": CORE_REVISION, "core_sources": deepcopy(CORE_REFERENCES),
    }, subject_id=name, policy_epoch=EPOCH, at=AT), witness


def recorded_run(relation: Record, *, result: str = "verified", statement: list[str] | None = None) -> Record:
    """Supply a scripted conformance receipt without generating or verifying proofs."""
    suite = suite_for(relation)
    circuit = relation["payload"]["circuit"]
    key = relation["payload"]["key"]
    return seal(
        kind="conformance.run", subject_id=f"{relation['envelope']['subject']['id']}#zkml-fixture-run",
        purpose="synthetic_test", actor=RECORDER, policy_epoch=EPOCH, created_at=AT,
        inputs=[reference("relation", relation), {
            "role": "proof_artifact", "id": "synthetic:zkml-artifact", "revision": "1", "digest": sha256(ARTIFACT),
        }],
        payload={
            "schema_version": "1.0.0", "suite": payload_digest(suite["payload"]),
            "contract": suite["payload"]["contract"],
            "implementation": {"id": RECORDER["id"], "revision": "1", "language": "python", "digest": sha256(b"fixture-v1")},
            "configuration": {"library_lock": sha256(b"synthetic-lock-v1"), "toolchain": "synthetic",
                              "target": "synthetic", "flags": []},
            "observations": [], "relation": circuit["digest"], "key": key["digest"],
            "receipts": [{
                "case": CASE, "revision": "1", "contract": suite["payload"]["contract"]["digest"],
                "relation": circuit["digest"], "key": key["digest"], "verifier": key["verifier"],
                "public_inputs": public_inputs(relation) if statement is None else statement,
                "result": result, "expires_at": key["expires_at"],
            }],
        },
    )


def replay() -> dict:
    rows = []
    for operation, variants in CASES.items():
        for index in range(len(variants)):
            relation, witness = fixture(operation, index)
            run = recorded_run(relation)
            pin = ReceiptPin(relation["envelope"]["digest"], run["envelope"]["digest"], sha256(ARTIFACT), EPOCH)
            result = assess(relation, at=AT, epoch=EPOCH, witness=witness, run=run, pin=pin)
            cost = proof_cost(relation, at=AT, epoch=EPOCH)
            rows.append({"operation": operation, "variant": index, "assessment": result, "cost": cost})
    _, error = quantize(3, 8, scale=4, bound=32)
    disagreements = sum(
        any(row["assessment"]["payload"][axis] != "matches_fixture"
            for axis in ("arithmetic", "recorded_verification"))
        for row in rows
    ) + (error != Fraction(1, 8))
    return {
        "schema_version": "1.0.0", "scope": "synthetic_only", "variants": rows,
        "disagreements": disagreements,
        "quantization_example": {"error_numerator": error.numerator, "error_denominator": error.denominator},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure", action="store_true", help="Report one replay's local wall time and process high-water RSS.")
    args = parser.parse_args()
    start = perf_counter_ns()
    report = replay()
    if args.measure:
        report["local_replay"] = {
            "elapsed_ns": perf_counter_ns() - start,
            "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
        }
    sys.stdout.buffer.write(canonical(report) + b"\n")
    return int(report["disagreements"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
