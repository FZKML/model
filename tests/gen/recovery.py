"""Synthetic historical reconciliation (#3)."""

from support import ACTOR, NOW, copy, digest, encode, reseal

from fzkml_common import seal
from recovery import History, assess, read_batch, resolve_label, source_report, withdraw

SPACE = "SYNTHETIC-LOCAL"


def tables() -> dict:
    return {
        "sources": ("id", [{"id": "S-1", "title": "one"}, {"id": "S-2", "title": "two"}]),
        "evidence": ("evidence_id", [{"evidence_id": "E-1", "source_id": "S-1"}]),
        "connection_test": ("id", [{"id": "T-1"}]),
        "evaluator_only_answers": ("id", [{"id": "A-1"}]),
    }


def payload() -> dict:
    history = History()
    batch = read_batch(SPACE, tables())
    runs = [history.absorb(batch), history.absorb(batch)]
    return {
        "schema_version": "1.0.0",
        "synthetic": True,
        "assigns_new_work": False,
        "counts": assess({"files": 3, "rows": 3, "archives": 1}, {"rows": 3, "files": 2}),
        "labels": [
            resolve_label(
                "X1",
                SPACE,
                [{"namespace": SPACE, "label": "X1", "revision": "r1", "digest": digest("a")}],
            ),
            resolve_label("X2", SPACE, [{"namespace": "other-project", "label": "X2"}]),
        ],
        "batches": [
            {"digest": batch.digest, **run, "excluded_tables": len(batch.excluded)} for run in runs
        ],
        "unresolved": [{"code": "original_not_found", "question": "Where is the original of X2?"}],
        "limitations": ["Synthetic example. It describes no real research package."],
    }


def package(name: str) -> str:
    return digest(name)


def two_sources() -> History:
    """Package "a" has three rows. Package "b" repeats two of them and changes one."""
    history, changed = History(), tables()
    history.absorb(read_batch(SPACE, tables()), package=package("a"))
    changed["sources"][1][0]["title"] = "other"
    history.absorb(read_batch(SPACE, changed), package=package("b"))
    return history


def private(payload: dict) -> dict:
    return seal(
        kind="recovery.history", subject_id="synthetic:recovery:history", payload=payload,
        purpose="evidence", actor=ACTOR, policy_epoch=0, created_at=NOW,
    )


def sources() -> dict:
    history = two_sources()
    withdraw(history, package("b"), "rights_withdrawn")
    return seal(
        kind="recovery.sources", subject_id="synthetic:recovery:sources", purpose="evidence", actor=ACTOR,
        policy_epoch=0, created_at=NOW, outcome="NO_DECISION", reasons=["sources_incomplete"],
        payload=source_report(history, {"sources": 2, "evidence": 1}, [package("a"), package("c")], {package("a"): "present"}),
    )


def first_version() -> dict:
    """As it was before sources were kept."""
    old = History()
    old.absorb(read_batch(SPACE, tables()))
    payload = old.save()
    for key in ("sources", "refused"):
        del payload[key]
    for row in payload["rows"]:
        del row["batches"]
    return private(payload | {"schema_version": "1.0.0"})


def saved_history() -> dict:
    history = History()
    history.absorb(read_batch(SPACE, tables()))
    changed = tables()
    changed["sources"][1][0]["title"] = "other"
    history.absorb(read_batch(SPACE, changed))
    return seal(
        kind="recovery.history", subject_id="synthetic:recovery:history", payload=history.save(),
        purpose="evidence", actor=ACTOR, policy_epoch=0, created_at=NOW,
    )


def build() -> dict[str, bytes]:
    record = seal(
        kind="recovery.reconciliation",
        subject_id="synthetic:recovery:1",
        payload=payload(),
        purpose="evidence",
        actor=ACTOR,
        policy_epoch=0,
        created_at=NOW,
        outcome="NO_DECISION",
        reasons=["original_not_found"],
    )
    wave, leak = copy(record), copy(record)
    wave["payload"]["assigns_new_work"] = True
    leak["payload"]["batches"][0]["rows"] = ["S-1"]
    history = saved_history()
    merged = copy(history)
    merged["payload"]["conflicts"][0]["code"] = "resolved_by_order"
    after = two_sources()
    withdraw(after, package("a"), "source_withdrawn")
    named, hidden = copy(sources()), copy(sources())
    named["payload"]["gaps"][0]["package"] = digest("a")
    hidden["payload"]["status"] = "complete"
    return {
        "valid/history-first-version.json": encode(first_version()),
        "valid/history-after-a-withdrawal.json": encode(private(after.save())),
        "valid/sources.json": encode(sources()),
        "invalid/unknown_field--sources-that-name-a-package.json": encode(reseal(named)),
        "invalid/schema_violation--sources-that-hide-their-gaps.json": encode(reseal(hidden)),
        "valid/history.json": encode(history),
        "invalid/schema_violation--conflict-resolved-by-order.json": encode(reseal(merged)),
        "valid/reconciliation.json": encode(record),
        "invalid/schema_violation--assigns-a-wave.json": encode(reseal(wave)),
        "invalid/unknown_field--row-content.json": encode(reseal(leak)),
    }
