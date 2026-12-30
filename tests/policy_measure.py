"""How long permission checks take as the governance store grows (#164, #165). Synthetic, offline.

  PYTHONPATH=src:tests python3 tests/policy_measure.py build FILE GRANTS
  PYTHONPATH=src:tests python3 tests/policy_measure.py run FILE [--scan | --old] [CHECKS SOURCES]
  PYTHONPATH=src:tests python3 tests/policy_measure.py write FILE
  PYTHONPATH=src:tests python3 tests/policy_measure.py migrate FILE

``build`` writes sealed records in bulk, without the indexes. The first ``run`` or ``write`` adds them, so use a copy.
``run`` asks for CHECKS decisions about SOURCES files each. ``--scan`` uses the lookup from before the index on the same
file, and ``--old`` also the evaluation from before #165. All give the same ``answers``. ``write`` times appends with the indexes and without them.
"""

import hashlib
import json
import random
import resource
import sqlite3
import statistics
import sys
import time
from pathlib import Path
from typing import Any
from unittest import mock

from fzkml_common import Ledger, Record, canonical, reference
from fzkml_common.canonical import envelope_digest, payload_digest
from fzkml_common.ledger import _EQUAL, _INDEXED, transaction
from policy import RightsEngine
from rights_reference import OLD_FIND, Reference, reason, scan
from rights_support import READER, RightsWorld
from source_support import git, repository, subject
from trust_support import T1

FILES_PER_REPOSITORY = 100
SEED = 164


INSERT = "INSERT INTO records (digest, kind, subject, revision, policy_epoch, body) VALUES (?, ?, ?, ?, ?, ?)"


def drop_indexes(ledger: Ledger) -> None:
    """Turn a database back into one from before #164."""
    for name, _ in _INDEXED.values():
        ledger.db.execute(f"DROP INDEX IF EXISTS {name}")


def remade(
    template: Record, subject_id: str, payload: dict[str, Any], previous: Record | None = None,
    links: tuple[dict[str, str], ...] = (),
) -> Record:
    """A record like ``template``, with the right digests."""
    revision = previous["envelope"]["revision"] + 1 if previous else 1
    inputs = [*links, *([reference("supersedes", previous)] if previous else [])]
    envelope = {
        **template["envelope"], "subject": {"id": subject_id, "digest": payload_digest(payload)}, "revision": revision,
        "inputs": sorted(inputs, key=lambda item: (item["role"], item["id"], item["revision"], item["digest"])),
    }
    del envelope["digest"]
    envelope["digest"] = envelope_digest(envelope)
    return {"envelope": envelope, "payload": payload}


def insert(ledger: Ledger, records: list[Record]) -> None:
    ledger.db.executemany(
        INSERT,
        [(item["envelope"]["digest"], item["envelope"]["kind"], item["envelope"]["subject"]["id"],
          item["envelope"]["revision"], item["envelope"]["policy_epoch"], canonical(item)) for item in records],
    )


def build(path: Path, grants: int) -> None:
    """``grants`` grant records in all: one in ten is withdrawn later, one in twenty is a prohibition."""
    world = RightsWorld(store=str(path))
    records, choose = world.store.records, random.Random(SEED)
    # One real pass gives a template of each kind.
    repo = repository(number="1")
    world.add(repo)
    file = world.add(git("blob", b"template", repo))
    grant = world.grant(file, "template", operations=["retrieval"])
    seen = {kind: records.history(kind) for kind in ("source.occurrence", "source.identity")}
    repo_seen, file_seen = seen["source.occurrence"]
    done, number, home, home_seen = 1, 0, repo, repo_seen
    started = time.perf_counter()
    # Schema checks take most of the time. They are left out here and made up for on a sample below.
    with mock.patch("fzkml_common.envelope.validate"), transaction(world.store.db):
        while done < grants:
            if number % FILES_PER_REPOSITORY == 0:
                home = repository(number=str(number + 2))
                about = {**repo_seen["payload"], "identity": subject(home), "revision": home["payload"]["revision"]}
                home_seen = remade(repo_seen, f"source:occurrence:{number:064x}", about, links=(reference("identity", home),))
                insert(records, [home, home_seen])
            blob = git("blob", b"synthetic %d" % number, home)
            body = blob["payload"]
            about = {**file_seen["payload"], "identity": subject(blob), "revision": body["revision"],
                     "artifact_digest": body["artifact"]["digest"]}
            batch = [blob, remade(file_seen, f"source:occurrence:{number + (1 << 200):064x}", about,
                                  links=(reference("identity", blob), reference("repository", home)))]
            effect = "prohibit" if choose.random() < 0.05 else "permit"
            wanted = {**grant["payload"], "identity": subject(blob), "revision": body["revision"],
                      "artifact_digest": body["artifact"]["digest"], "effect": effect}
            first = remade(grant, f"rights:grant:{number}", wanted)
            batch.append(first)
            done += 1
            if choose.random() < 0.1 and done < grants:
                batch.append(remade(first, f"rights:grant:{number}", {**wanted, "status": "withdrawn"}, previous=first))
                done += 1
            insert(records, batch)
            number += 1
    rows = records.db.execute("SELECT body FROM records ORDER BY random() LIMIT 300").fetchall()
    for row in rows:
        records.reader.load(row[0])
    drop_indexes(records)
    print(json.dumps({"grants": records.count("rights.grant"), "build_s": round(time.perf_counter() - started, 1)}))
    world.close()


def write(path: Path, batch: int = 500, rounds: int = 10) -> dict[str, Any]:
    """Median time of one insert, and of one whole append with its checks. Nothing is kept."""
    ledger = Ledger(path)
    row = ledger.db.execute("SELECT body FROM records WHERE kind = 'rights.grant' LIMIT 1").fetchone()
    record = ledger.reader.load(row[0])
    fresh = [remade(record, f"rights:grant:new-{item}", record["payload"]) for item in range(batch)]
    found: dict[str, Any] = {"grants": ledger.count("rights.grant")}
    for name in ("index", "plain"):
        inserts, appends = [], []
        for _ in range(rounds):
            for values, work in ((inserts, insert), (appends, lambda ledger, items: [ledger.append(item) for item in items[:25]])):
                ledger.db.execute("BEGIN IMMEDIATE")
                start = time.perf_counter()
                work(ledger, fresh)  # type: ignore[operator]
                values.append((time.perf_counter() - start) * 1e6 / (batch if work is insert else 25))
                ledger.db.execute("ROLLBACK")
        found[f"insert_{name}_us"] = round(statistics.median(inserts), 1)
        found[f"append_{name}_us"] = round(statistics.median(appends), 1)
        drop_indexes(ledger)
    ledger.close()
    return found


def _grant_bytes(db: sqlite3.Connection) -> tuple[int, str]:
    counted, digest = 0, hashlib.sha256()
    for (body,) in db.execute("SELECT body FROM records WHERE kind = 'rights.grant' ORDER BY seq"):
        digest.update(body + b"\n")
        counted += 1
    return counted, "sha256:" + digest.hexdigest()


def migrate(path: Path) -> dict[str, Any]:
    """Measure creating the existing indexes and reopening a generated legacy store."""
    size_before = path.stat().st_size
    reader = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        before = _grant_bytes(reader)
        old = [row[3] for row in reader.execute("EXPLAIN QUERY PLAN " + OLD_FIND, ("rights.grant", "identity", "absent"))]
    finally:
        reader.close()
    start = time.perf_counter()
    ledger = Ledger(path)
    opened = time.perf_counter() - start
    try:
        plan = [row[3] for row in ledger.db.execute(
            "EXPLAIN QUERY PLAN " + _EQUAL["identity"], ("rights.grant", "absent"))]
        after = _grant_bytes(ledger.db)
        missing = ledger.find("rights.grant", "identity", "absent")
    finally:
        ledger.close()
    start = time.perf_counter()
    reopened = Ledger(path)
    warm = time.perf_counter() - start
    try:
        again = _grant_bytes(reopened.db)
    finally:
        reopened.close()
    if before != after or before != again or missing:
        raise ValueError("grant history changed during migration")
    return {"grants": before[0], "ordered_grant_bytes": before[1], "scan_plan": old, "indexed_plan": plan,
            "migration_ms": round(1000 * opened, 3), "reopen_ms": round(1000 * warm, 3),
            "bytes_before": size_before, "bytes_after": path.stat().st_size,
            "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(len(values) * share))]


def run(path: Path, mode: str, checks: int, sources: int) -> dict[str, Any]:
    if mode != "new":
        Ledger.find = lambda self, kind, field, value: scan(self, kind, field, value)  # type: ignore[method-assign]
    began = time.perf_counter()
    world = RightsWorld(store=str(path))
    opened = time.perf_counter() - began
    if mode == "old":
        world.engine = Reference(world.store, world.ledger, world.authority)
    records = world.store.records
    choose = random.Random(SEED)
    names = [row[0] for row in records.db.execute(
        "SELECT DISTINCT subject FROM records WHERE kind = 'source.identity' AND subject LIKE 'source:git_blob:%' ORDER BY seq")]
    lookups, decided, used, allowed, answers = [], [], [], [], []
    cpu = time.process_time()
    for _ in range(checks):
        picked = [records.head("source.identity", name) for name in choose.sample(names, sources)]
        start = time.perf_counter()
        for item in picked:
            records.find("rights.grant", "identity", subject(item))  # type: ignore[arg-type]
        lookups.append((time.perf_counter() - start) * 1000 / sources)
        asked = world.ask(*picked)  # type: ignore[arg-type]
        start = time.perf_counter()
        decision = world.engine.decide(asked, T1)
        decided.append((time.perf_counter() - start) * 1000)
        answers.append([decision["payload"][key] for key in ("allowed", "reason", "grants", "expires_at")])
        if decision["payload"]["allowed"]:
            allowed.append((decision, subject(picked[0])))  # type: ignore[arg-type]
            start = time.perf_counter()
            with world.engine.using(decision, principal=READER, operation="retrieval", identity=subject(picked[0]), now=T1):  # type: ignore[arg-type]
                pass
            used.append((time.perf_counter() - start) * 1000)
    cpu = time.process_time() - cpu
    rounds: dict[str, list[float]] = {"each": [], "batch": []}
    for _ in range(1 if mode == "old" else 5):
        for name, ask in (("each", one_by_one), ("batch", batch)):
            if name == "batch" and mode == "old":
                continue  # There was no such call.
            start = time.perf_counter()
            assert ask(world.engine, allowed) == [None] * len(allowed)
            rounds[name].append((time.perf_counter() - start) * 1000 / max(1, len(allowed)))
    found = {
        "grants": records.count("rights.grant"), "mode": mode, "checks": checks, "sources": sources,
        "allowed": len(allowed), "open_ms": round(opened * 1000, 1), "cpu_s": round(cpu, 2),
        "decisions_per_s": round(1000 / statistics.mean(decided), 1), "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "db_mb": round(path.stat().st_size / 1e6, 2), "answers": digest_of(answers),
    }
    for name, values in (("lookup", lookups), ("decide", decided), ("use", used)):
        if values:
            found[f"{name}_p50_ms"] = round(statistics.median(values), 3)
            found[f"{name}_p95_ms"] = round(percentile(values, 0.95), 3)
    for name, values in rounds.items():
        if values and allowed:
            found[f"again_{name}_ms"] = round(statistics.median(values), 3)
    world.close()
    return found


def one_by_one(engine: RightsEngine, uses: list[tuple[Record, str]]) -> list[str | None]:
    return [reason(engine, item, name, principal=READER, operation="retrieval", now=T1) for item, name in uses]


def batch(engine: RightsEngine, uses: list[tuple[Record, str]]) -> list[str | None]:
    return engine.refusals(uses, principal=READER, operation="retrieval", now=T1)


def digest_of(value: Any) -> str:
    return payload_digest({"answers": value})[7:23]


if __name__ == "__main__":
    command, file, *rest = sys.argv[1:]
    if command == "build":
        build(Path(file), int(rest[0]))
    elif command == "write":
        print(json.dumps(write(Path(file))))
    elif command == "migrate":
        print(json.dumps(migrate(Path(file))))
    else:
        mode = "old" if "--old" in rest else "scan" if "--scan" in rest else "new"
        numbers = [int(item) for item in rest if item.isdigit()] or [40, 1]
        print(json.dumps(run(Path(file), mode, *numbers)))
