"""Synthetic hosted and native runs (#36). The numbers mean nothing."""

import hashlib
import json
from typing import Any

from fzkml_common import Record, payload_digest
from os_assurance.conformance import CORE, compare, run
from os_assurance.conformance.plan import conformance, plan, verifier_plan
from support import NOW, digest, encode

from .machine import KERNEL, TARGET, emulator, seal, tampered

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
        "schema_version": "1.1.0", "encoding": {"id": "synthetic-encoding", "specification": digest("f")},
        "code_registry": digest("0"), "measurement": {"memory_bytes": "peak_heap", "steps": "operations"},
        "unsupported": [], "role": "hosted", "workload": "inference",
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


LATER = ("encoding", "code_registry", "measurement", "unsupported")


def old(body: dict[str, Any]) -> dict[str, Any]:
    """The same run in format 1.0.0."""
    return {**{key: value for key, value in body.items() if key not in LATER}, "schema_version": "1.0.0"}


def case(name: str, outcome: str = "COMPUTED", code: str | None = None, mark: str = "c") -> dict[str, Any]:
    inputs = [{"name": "x", "digest": digest(mark), "dtype": "i8", "shape": [2, 2]}]
    return {"case": name, "inputs": inputs, "fixture": payload_digest(inputs), "outcome": outcome, "code": code,
            "note": "Synthetic"}


CASES = [case("good"), case("bad-shape", "REJECTED", "bad-shape", "d"), case("no-softmax", "UNSUPPORTED", None, "e")]


def agreed(**changes: Any) -> Record:
    first = hosted()
    return plan({**{key: first[key] for key in ("workload", "numeric_contract", "artifact", "encoding",
                                                "code_registry", "limits")},
                 "upstream": {"repository": CORE, "revision": REVISION}, "repeats": 2, "cases": CASES,
                 "codes_without_case": ["never-tried"], "limitations": [], **changes},
                created_at=NOW, subject="synthetic:plan")


BOOTS = [seal(emulator(), f"synthetic:boot-{number}") for number in (1, 2)]


def answer(item: dict[str, Any], boot: Record | None = None, **changes: Any) -> Record:
    """What a correct implementation says to one case, hosted or in one boot."""
    body = {"fixture": {"id": item["case"], "digest": item["fixture"]}, "inputs": item["inputs"],
            "outcome": item["outcome"], "code": item["code"]}
    if item["outcome"] != "COMPUTED":
        body["outputs"] = []
    if item["outcome"] == "UNSUPPORTED":
        body |= {"operators": ["matmul", "softmax"], "unsupported": ["softmax"]}
    if boot is not None:
        return execute(native(**{**body, "machine_evidence": boot["envelope"]["digest"], **changes}))
    return execute(hosted(**{**body, **changes}))


def went(**changes: Any) -> Record:
    options: dict[str, Any] = {
        "hosted": [answer(item) for item in CASES],
        "native": [answer(item, boot) for item in CASES for boot in BOOTS],
        "machines": BOOTS, "kernel": KERNEL, "machine": "qemu:q35:tcg", "environment": "emulator",
        "backend": "scalar", "created_at": NOW, "contract": Numbers(), "merged_revisions": MERGED, **changes}
    return conformance(options.pop("agreed", None) or agreed(), **options)


ROOT = "specs/vectors/pilot-a1"


def core(**changes: bytes | None) -> dict[str, bytes | None]:
    """The layout of Core's verifier vectors, with invented bytes."""
    files = {"keys/registry.json": b"{}", "round.json": b"{}", "positive-001/envelope.json": b"yes",
             "wrong-key-001/envelope.json": b"no"}
    listing = {
        "envelope_contract": "specs/contribution-envelope-v1.json", "rejection_codes": "specs/rejection-codes-v1.json",
        "files": [{"path": path, "sha256": hashlib.sha256(data).hexdigest()} for path, data in files.items()],
        "vectors": [
            {"name": "positive-001", "expected_code": "accepted", "expected_exit": 0, "note": "Synthetic"},
            {"name": "wrong-key-001", "expected_code": "wrong-key", "expected_exit": 3, "note": "Synthetic"},
            {"name": "oversized", "expected_code": "too-large", "expected_exit": 3, "note": "Synthetic"}]}
    return {
        f"{ROOT}/manifest.json": json.dumps(listing).encode(),
        "specs/contribution-envelope-v1.json": json.dumps({"check_order": [
            ["Too large", "too-large"], ["Wrong key", "wrong-key"], ["The rest", "see elsewhere"]]}).encode(),
        "specs/rejection-codes-v1.json": json.dumps({"codes": [
            {"code": "wrong-key"}, {"code": "too-large"}, {"code": "unrelated"}]}).encode(),
        **{f"{ROOT}/{path}": data for path, data in files.items()}, **changes}


def from_core(files: dict[str, bytes | None]) -> Record:
    return verifier_plan(REVISION, files.get, numeric_contract=CONTRACT, artifact=digest("d"),
                         limits={"memory_bytes": 4096, "steps": 100}, repeats=3, created_at=NOW)


def build() -> dict[str, bytes]:
    reject = {**VERIFIER, "outcome": "REJECTED", "code": "synthetic-code"}
    other = [{"name": "layer1", "digest": digest("1")}, {"name": "layer2", "digest": digest("9")}]
    first = execute(native())
    return {
        "valid/hosted-1-0.json": encode(execute(old(hosted()))),
        "valid/native-unsupported.json": encode(answer(CASES[2], BOOTS[0])),
        "valid/plan-inference.json": encode(agreed()),
        "valid/plan-verifier.json": encode(from_core(core())),
        "valid/conformance.json": encode(went()),
        "valid/conformance-nothing-ran.json": encode(went(hosted=[], native=[], machines=[])),
        "invalid/schema_violation--plan-with-one-repeat.json": encode(tampered(agreed(), repeats=1)),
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
