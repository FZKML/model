"""Synthetic historical reconciliation (#3)."""

from support import ACTOR, NOW, copy, digest, encode, reseal

from fzkml_common import seal
from recovery import History, assess, read_batch, resolve_label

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
    return {
        "valid/history.json": encode(history),
        "invalid/schema_violation--conflict-resolved-by-order.json": encode(reseal(merged)),
        "valid/reconciliation.json": encode(record),
        "invalid/schema_violation--assigns-a-wave.json": encode(reseal(wave)),
        "invalid/unknown_field--row-content.json": encode(reseal(leak)),
    }
