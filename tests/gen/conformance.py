"""Conformance suite, run and report fixtures over a synthetic contract."""

from support import ACTOR, NOW, copy, encode, reseal
from toy_conformance import CONFIGURATION, IDENTITY, graph

from conformance import Reading, answer, contract_from_graph, hand_suite, seal_report
from fzkml_common import seal


def build() -> dict[str, bytes]:
    contract = contract_from_graph(graph())
    questions = hand_suite(contract)

    def record(name: str, payload: dict) -> dict:
        return seal(
            kind=f"conformance.{name}", subject_id=f"synthetic:conformance:{name}", payload=payload,
            purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
        )

    suite = record("suite", questions)
    observed = answer(questions, Reading(contract), identity=IDENTITY, configuration=CONFIGURATION)
    run, other = record("run", observed), copy(observed)
    other["contract"]["version"] = "synthetic-2.0.0"
    merged = copy(seal_report(suite, run, actor=ACTOR, created_at=NOW))
    merged["payload"]["axes"] = merged["payload"]["axes"][:1]
    return {
        "valid/suite.json": encode(suite),
        "valid/run.json": encode(run),
        "valid/report.json": encode(seal_report(suite, run, actor=ACTOR, created_at=NOW)),
        "valid/report-incompatible-contract.json": encode(
            seal_report(suite, record("run", other), actor=ACTOR, created_at=NOW)
        ),
        "invalid/schema_violation--report-with-one-axis.json": encode(reseal(merged)),
    }
