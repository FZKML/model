"""Specification graph and trace fixtures over a synthetic contract."""

from support import ACTOR, NOW, copy, encode, reseal
from toy_spec import CONTRACT, FILES, OBLIGATIONS, rules, source

from fzkml_common import seal
from spec_graph import build as build_graph
from spec_graph import seal_trace


def _record(**changed: str) -> dict:
    return seal(
        kind="spec_graph.graph", subject_id="synthetic:spec:toy",
        payload=build_graph(source(**changed), [CONTRACT], rules(), OBLIGATIONS).payload,
        purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
    )


def build() -> dict[str, bytes]:
    good = _record()
    drift = _record(host_rs=FILES["host.rs"].replace("even", "up"))
    gap = _record(host_rs="")
    vague = copy(good)
    vague["payload"]["nodes"][-1]["value"] = {"type": "rounding", "mode": "approximately"}

    def trace(record: dict) -> bytes:
        return encode(seal_trace(record, "toy:spec/rounding", actor=ACTOR, created_at=NOW))

    return {
        "valid/graph.json": encode(good),
        "valid/trace-linked.json": trace(good),
        "valid/trace-contradicted.json": trace(drift),
        "valid/trace-unknown.json": trace(gap),
        "invalid/schema_violation--unnamed-rounding.json": encode(reseal(vague)),
    }
