"""Synthetic hosted and native runs (#36). The numbers mean nothing."""

from typing import Any

from fzkml_common import Record
from os_assurance.conformance import CORE, compare, run
from support import NOW, digest, encode

from .machine import TARGET, emulator, seal, tampered

REVISION = "c" * 40
CONTRACT = digest("a")
MACHINE = seal(emulator(), "synthetic:native-machine")
MERGED = frozenset({REVISION})


class Numbers:
    """Stands in for #29: two operators, one number type."""

    def supports(self, contract: str, operator: str) -> bool:
        return contract == CONTRACT and operator in ("matmul", "requantize")

    def supports_dtype(self, contract: str, dtype: str) -> bool:
        return contract == CONTRACT and dtype == "i8"


def hosted(**changes: Any) -> dict[str, Any]:
    return {
        "role": "hosted", "workload": "inference",
        "upstream": {"repository": CORE, "revision": REVISION, "status": "MERGED", "release": None},
        "numeric_contract": CONTRACT, "fixture": {"id": "synthetic-fixture", "digest": digest("b")},
        "inputs": [{"name": "x", "digest": digest("c"), "dtype": "i8", "shape": [2, 2]}],
        "artifact": digest("d"), "parser": "synthetic-parser", "graph": digest("e"),
        "operators": ["matmul", "requantize"],
        "quantization": [{"tensor": "x", "scale": {"numerator": 1, "denominator": 128, "zero_point": 0,
                                                   "rounding": "half_even"}}],
        "limits": {"memory_bytes": 4096, "steps": 100}, "used": {"memory_bytes": 1024, "steps": 10},
        "backend": {"id": "scalar", "kind": "scalar", "target": "x86_64-unknown-linux-gnu"},
        "environment": "host", "machine_evidence": None, "outcome": "COMPUTED", "code": None,
        "outputs": [{"name": "layer1", "digest": digest("1")}, {"name": "layer2", "digest": digest("2")}],
        **changes,
    }


def native(**changes: Any) -> dict[str, Any]:
    return hosted(**{
        "role": "native", "environment": "emulator", "machine_evidence": MACHINE["envelope"]["digest"],
        "backend": {"id": "scalar", "kind": "scalar", "target": TARGET}, **changes})


def execute(body: dict[str, Any], subject: str = "synthetic:run") -> Record:
    return run(body, created_at=NOW, subject=subject)


def parity(a: dict[str, Any], b: dict[str, Any], **options: Any) -> Record:
    return compare(execute(a), execute(b), **{
        "machine": MACHINE, "created_at": NOW, "contract": Numbers(), "merged_revisions": MERGED, **options})


VERIFIER = {"workload": "verifier", "graph": None, "operators": [], "quantization": [], "outputs": []}


def build() -> dict[str, bytes]:
    reject = {**VERIFIER, "outcome": "REJECTED", "code": "synthetic-code"}
    other = [{"name": "layer1", "digest": digest("1")}, {"name": "layer2", "digest": digest("9")}]
    first = execute(native())
    return {
        "valid/hosted-inference.json": encode(execute(hosted())),
        "valid/native-inference.json": encode(first),
        "valid/parity-equal.json": encode(parity(hosted(), native())),
        "valid/parity-first-mismatch.json": encode(parity(hosted(), native(outputs=other))),
        "valid/hosted-verifier-reject.json": encode(execute(hosted(**reject))),
        "valid/parity-verifier-reject.json": encode(parity(hosted(**reject), native(**reject))),
        "valid/parity-no-numeric-contract.json": encode(parity(hosted(), native(), contract=None)),
        "invalid/schema_violation--float-scale.json": encode(
            tampered(first, quantization=[{"tensor": "x", "scale": "0.0078125"}])),
    }
