"""Seeded gateway render parity, using real local policy and synthetic model replies.

Run with PYTHONPATH=src:tests:tools python3 tests/answer_context_parity.py 1000.
Each event first records mock inference, then applies the event at the final output boundary.
"""

import argparse
import json
import os
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import claim_graph
from engineering_query.bench import world
from engineering_query.demo import CORE, request
from engineering_query.workspace import Claims
from fzkml_common import ContractError, canonical, sha256
from gateway.__main__ import fresh, lines
from gateway.desk import Desk
from offline import install

EVENTS = ("unchanged", "withdrawal", "revocation", "moved_ref", "withdrawn_revision", "missing_blob",
          "contradiction", "expired_claim", "clock_advanced", "new_epoch")
CLAIM = "claim:sum-refuses-overflow"
EXPIRY = "2030-01-01T00:02:00Z"


class ReachedRender(Exception):
    pass


def change_claim(desk: Desk, expire: bool) -> None:
    commit = desk.commits[CORE, "r1"]
    revision = desk.workspace.get(CORE, commit)
    assert revision is not None and revision.claims is not None
    graph, places = revision.claims.graph, dict(revision.claims.places)
    nodes, edges = dict(graph.nodes), list(graph.edges)
    if expire:
        nodes[CLAIM] = nodes[CLAIM] | {"expires_at": EXPIRY}
    else:
        original, key = "run:sum-cases", "run:synthetic-conflict"
        nodes[key] = nodes[original] | {"id": key, "outcome": "FAIL"}
        places[key] = places[original]
        edges.append(claim_graph.edge("contradicts", nodes[key], nodes[CLAIM]))
    desk.workspace.withdraw(CORE, commit)
    desk.workspace.add(replace(revision, claims=Claims(claim_graph.Graph(nodes.values(), edges), places)))


def _queries(desk: Desk, rich: bool) -> list[dict[str, Any]]:
    if rich:
        return [request(desk, "evidence", CLAIM, "r1")]
    return [{"schema_version": "1.0.0", "question": kind, "symbol": f"{CORE}#item:big::part0::{name}",
             "caller": "worker:reader", "purpose": "engineering", "audience": "organization",
             "destination": "local_model", "repositories": [{"id": CORE, "commit": desk.commits[CORE, "r2"],
                                                               "base": None}]}
            for kind, name in (("definition", "f0"), ("affected", "f0"), ("definition", "f1"), ("dependencies", "f1"))]


def _capture(desk: Desk, rich: bool, rng: random.Random) -> list[tuple[Any, ...]]:
    session = desk.session()
    packets = []

    def render(*args: Any) -> None:
        packets.append(args)
        raise ReachedRender

    for query in _queries(desk, rich):
        for fallback in ("none", "retrieval_only"):
            asked = desk.question(query, seed=rng.randrange(1 << 20), fallback=fallback)
            with patch.object(desk.answerer, "_show", render):
                try:
                    result = desk.answerer.answer(session, asked)
                except ReachedRender:
                    continue
            raise RuntimeError(f"synthetic {query['question']} prerequisite did not reach render: {result.reason}")
    return packets


def _mutate(desk: Desk, event: str) -> None:
    commit, path = desk.commits[CORE, "r2"], "src/part0.rs"
    if event == "withdrawal":
        desk.withdraw_right(CORE, path)
    elif event == "revocation":
        for source in desk.files[CORE, path]:
            for grant in desk.grants[source["envelope"]["subject"]["id"]]:
                desk.store.revoke(grant["envelope"]["digest"])
    elif event == "moved_ref":
        desk.workspace.refs.observe(CORE, "main", desk.commits[CORE, "r1"], set())
    elif event == "withdrawn_revision":
        desk.workspace.withdraw(CORE, commit)
    elif event == "missing_blob":
        revision = desk.workspace.get(CORE, commit)
        assert revision is not None
        def missing(_oid: str) -> bytes:
            raise ContractError("citation_mismatch")
        # A registered revision can still lose access to its underlying bytes.
        object.__setattr__(revision.source, "blob", missing)
    elif event == "contradiction":
        change_claim(desk, expire=False)
    elif event in {"expired_claim", "clock_advanced"}:
        desk.now = EXPIRY
    elif event == "new_epoch":
        desk.store.advance_epoch(desk.ledger, "synthetic_advance")


def _family(number: int, count: int, seed: int) -> dict[str, Any]:
    event = EVENTS[number]
    rng = random.Random(seed + number)
    rich = event in {"contradiction", "expired_claim"}
    data = world(2)
    data["grants"][0]["operations"] = ["retrieval", "rag"]
    desk = fresh() if rich else Desk(data)
    try:
        if event == "expired_claim":
            change_claim(desk, expire=True)
        packets = _capture(desk, rich, rng)
        _mutate(desk, event)
        outcomes = Counter()
        results = []
        for trial in range(count):
            session, question, prepared, mode, reason, statements = rng.choice(packets)
            chosen = tuple(item for item in statements if rng.choice((True, False))) or statements[:1]
            checked = []
            for full in (False, True):
                desk.answerer.full_recomputation = full
                work = replace(prepared, facts=None if full else deepcopy(prepared.facts), verification=[])
                try:
                    answer = desk.answerer._show(session, question, work, mode, reason, chosen)
                except ContractError as error:
                    answer = desk.answerer._instead(session, question, work, error.code)
                payload = answer.record["payload"]
                checked.append([lines(answer), payload["passages"], payload["statements"]])
                expected_answer = event in {"unchanged", "clock_advanced"}
                if (answer.mode == "answered") != expected_answer:
                    raise RuntimeError(f"unexpected answer eligibility in {event} trial {trial}: {answer.reason}")
                if not expected_answer and (answer.statements or answer.passages or payload["passages"]):
                    raise RuntimeError(f"denied output in {event} trial {trial}")
            if checked[0] != checked[1]:
                raise RuntimeError(f"answer parity failure in {event} trial {trial}")
            outcomes[checked[0][0][0]] += 1
            results.append(sha256(canonical(checked[0])))
        return {"event": event, "cases": count, "prepared_prompts": len(packets), "outcomes": dict(outcomes),
                "digest": sha256(canonical(results))}
    finally:
        desk.store.close()
        desk.ledger.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=int, nargs="?", default=1000)
    parser.add_argument("--seed", type=int, default=234)
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args()
    if args.cases < len(EVENTS) or args.workers < 1:
        parser.error("use at least one case per event and a positive worker count")
    counts = [(args.cases + len(EVENTS) - 1 - index) // len(EVENTS) for index in range(len(EVENTS))]
    with ProcessPoolExecutor(args.workers, initializer=install) as workers:
        rows = list(workers.map(_family, range(len(EVENTS)), counts, [args.seed] * len(EVENTS)))
    print(json.dumps({"seed": args.seed, "cases": sum(row["cases"] for row in rows), "families": rows,
                      "parity_failures": 0, "unauthorized_outputs": 0}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
