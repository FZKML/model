"""Programme status fixtures (#147). The programme, its history and its pull requests are invented."""

from typing import Any

from fzkml_common import Record
from programme_status import build as build_report
from programme_support import Programme, plan
from support import copy, encode, reseal


def _records() -> dict[str, Record]:
    world = Programme()
    history = world.history
    world.merged("first", ("first.txt", "1"))
    history.branch("parent", ("parent.txt", "1"))
    head = history.branch("lost", ("lost.txt", "1"), start="parent")
    lost = world.pull(head, history.merge("lost", into="parent"), issue=2, base="parent")
    again = world.merged("again", ("lost.txt", "1"), issue=2)
    written = plan(replacements=[(lost, again)])
    snapshot = world.snapshot(written)
    world.close()
    return {"plan": written, "snapshot": snapshot, "report": build_report(snapshot, written)}


def _first(record: Record, *added: str) -> Record:
    """As version 1.0.0 had it, without what came later. Old files stay readable."""
    old = copy(record)
    old["payload"]["schema_version"] = "1.0.0"

    def strip(value: Any) -> None:
        if isinstance(value, dict):
            for key in added:
                value.pop(key, None)
        for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
            strip(item)

    strip(old["payload"])
    return reseal(old)


def build() -> dict[str, bytes]:
    records = _records()
    classes = "implementation", "waits_for", "decisions", "real_evidence", "classes", "committed_at"
    titled, shipped, accepted = copy(records["snapshot"]), copy(records["snapshot"]), copy(records["report"])
    titled["payload"]["pulls"][0]["title"] = "Invented title"
    shipped["payload"]["pulls"][0]["state"] = "SHIPPED"
    accepted["payload"]["issues"][0]["acceptance"] = "ACCEPTED"
    merged = copy(records["report"])
    del merged["payload"]["classes"]["acceptance_evidence_missing"]
    files = {
        "valid/plan.json": records["plan"], "valid/snapshot.json": records["snapshot"], "valid/report.json": records["report"],
        "valid/plan-first-version.json": _first(records["plan"], *classes),
        "valid/snapshot-first-version.json": _first(records["snapshot"], "committed_at", "carried_by", "after_base"),
        "valid/report-first-version.json": _first(records["report"], *classes),
        "invalid/schema_violation--report-that-hides-missing-evidence.json": reseal(merged),
        "invalid/unknown_field--snapshot-with-a-title.json": reseal(titled),
        "invalid/schema_violation--snapshot-with-unknown-state.json": reseal(shipped),
        "invalid/schema_violation--report-that-accepts.json": reseal(accepted),
    }
    return {name: encode(record) for name, record in files.items()}
