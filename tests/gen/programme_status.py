"""Programme status fixtures (#147). The programme, its history and its pull requests are invented."""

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


def build() -> dict[str, bytes]:
    records = _records()
    titled, shipped, accepted = copy(records["snapshot"]), copy(records["snapshot"]), copy(records["report"])
    titled["payload"]["pulls"][0]["title"] = "Invented title"
    shipped["payload"]["pulls"][0]["state"] = "SHIPPED"
    accepted["payload"]["issues"][0]["acceptance"] = "ACCEPTED"
    files = {
        "valid/plan.json": records["plan"], "valid/snapshot.json": records["snapshot"], "valid/report.json": records["report"],
        "invalid/unknown_field--snapshot-with-a-title.json": reseal(titled),
        "invalid/schema_violation--snapshot-with-unknown-state.json": reseal(shipped),
        "invalid/schema_violation--report-that-accepts.json": reseal(accepted),
    }
    return {name: encode(record) for name, record in files.items()}
