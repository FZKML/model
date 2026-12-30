"""Matched, offline answer benchmark for the synthetic Core/OS desk."""

import argparse
import cProfile
import json
import math
import platform
import random
import resource
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from engineering_query.bench import world as generated_world
from engineering_query.demo import CORE, QUESTIONS, request
from engineering_query.world import World
from fzkml_common import ContractError, canonical, sha256

from .__main__ import fresh, lines
from .context_facts import ContextFacts
from .desk import Desk


def spread(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {f"p{percent}": round(1000 * ordered[math.ceil(len(ordered) * percent / 100) - 1], 3)
            for percent in (50, 95, 99)}


def measure(count: int, seed: int, *, full: bool = False, symbols: int = 0, cold: bool = False,
            reuse_facts: bool = True) -> dict[str, Any]:
    clock = time.perf_counter
    began = clock()
    if symbols:
        data = generated_world(symbols)
        data["grants"][0]["operations"] = ["retrieval", "rag"]
        desk = Desk(data)
    else:
        desk = fresh()
    if full:
        desk.answerer.full_recomputation = True
    desk.answerer.reuse_facts = reuse_facts
    made = clock()
    session = desk.session()
    ready = clock()
    randomizer = random.Random(seed)
    questions = _generated(desk, symbols) if symbols else [
        request(desk, kind, symbol, head, base) for _, kind, symbol, head, base in QUESTIONS
    ]
    kinds = []
    while len(kinds) < count:
        cycle = list(range(len(questions)))
        randomizer.shuffle(cycle)
        kinds.extend(cycle)
    kinds = kinds[:count]
    samples: dict[str, list[float]] = defaultdict(list)
    shown, outcomes, workload = [], Counter(), []
    rights = session.access.engine
    cached_records = {"hits": 0, "misses": 0}
    reader = rights._reader
    load = reader.load

    def load_measured(data: bytes) -> Any:
        cached_records["hits" if data in reader.seen else "misses"] += 1
        return load(data)

    reader.load = load_measured
    time_in: dict[str, float] = defaultdict(float)
    context_facts = None
    facts_counts: Counter[str] = Counter()
    context_plan = desk.answerer._context_plan

    def capture_plan(payload: dict[str, Any], query: dict[str, Any], facts: ContextFacts | None) -> Any:
        nonlocal context_facts
        context_facts = facts
        return context_plan(payload, query, facts)

    desk.answerer._context_plan = capture_plan

    def timed(host: Any, method: str, stage: str) -> None:
        original = getattr(host, method)

        def run(*args: Any, **kwargs: Any) -> Any:
            start = clock()
            try:
                return original(*args, **kwargs)
            finally:
                time_in[stage] += clock() - start

        setattr(host, method, run)

    timed(session.access, "permitted", "rights_filter")
    timed(rights, "_require_usable", "rights_evaluation")
    timed(desk.workspace, "_build", "index_build")
    timed(desk.engine, "_answer", "dependency_traversal")
    timed(desk.engine, "check", "evidence_revalidation")
    timed(desk.answerer, "_retrieve", "evidence_retrieval")
    timed(desk.answerer, "_context_plan", "context_assembly")
    timed(desk.answerer, "_blob", "citation_reads")
    timed(desk.answerer, "_pack", "packing")
    timed(desk.answerer, "_show", "final_output")
    timed(session.counter, "count", "template_token_count")
    timed(desk.provider, "count", "mock_provider_count")
    timed(desk.provider, "complete", "mock_provider")
    stages = ("rights_filter", "rights_evaluation", "index_build", "dependency_traversal", "evidence_revalidation",
              "evidence_retrieval", "context_assembly", "citation_reads", "packing", "final_output",
              "template_token_count", "mock_provider_count", "mock_provider")
    try:
        warming = clock()
        if not cold:
            built = set()
            for number in kinds:
                query = questions[number] | {"destination": "local_model"}
                pins = canonical(query["repositories"])
                if pins not in built:
                    desk.engine.ask(session.access, query, desk.now)
                    built.add(pins)
        warm_ms = 1000 * (clock() - warming)
        for trial, number in enumerate(kinds):
            options = {"seed": randomizer.randrange(1 << 20), "fallback": "retrieval_only" if trial % 3 == 0 else "none"}
            asked = desk.question(questions[number], **options)
            workload.append([questions[number], options])
            time_in.clear()
            context_facts = None
            if cold:
                desk.workspace.forget_views()
            start = clock()
            answer = desk.answerer.answer(session, asked)
            elapsed = clock() - start
            provider = time_in["mock_provider_count"] + time_in["mock_provider"]
            samples["answer"].append(elapsed)
            samples["orchestration"].append(max(0.0, elapsed - provider))
            samples["cold_answer" if cold else "warm_answer"].append(elapsed)
            for stage in stages:
                samples[stage].append(time_in[stage])
            if context_facts is not None:
                facts_counts["hits"] += context_facts.hits
                facts_counts["misses"] += context_facts.misses
                facts_counts["peak_estimated_bytes"] = max(facts_counts["peak_estimated_bytes"], context_facts.size)
                facts_counts["peak_entries"] = max(facts_counts["peak_entries"], context_facts.spans)
            outcomes[answer.mode] += 1
            shown.append(lines(answer))
        commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
        hits, misses = cached_records["hits"], cached_records["misses"]
        product = getattr(rights, "_decision_reader", None)
        return {
            "commit": commit.stdout.strip() if commit.returncode == 0 else None,
            "full_recomputation": full,
            "reuse_context_facts": reuse_facts and not full,
            "temperature": "cold_views" if cold else "warm_views",
            "python": platform.python_version(), "platform": platform.platform(), "seed": seed, "trials": count,
            "workload": sha256(canonical(workload)), "visible_results": sha256(canonical(shown)),
            "distinct_queries": len(set(kinds)), "symbols": symbols or None,
            "case_counts": dict(sorted(Counter(questions[index]["question"] for index in kinds).items())),
            "outcomes": dict(sorted(outcomes.items())),
            "startup_ms": {"desk": round(1000 * (made - began), 3), "session": round(1000 * (ready - made), 3),
                           "prewarm_views": round(warm_ms, 3)},
            "latency_ms": {stage: spread(values) for stage, values in sorted(samples.items()) if values},
            "index_builds": desk.workspace.built,
            "throughput_answers_per_s": round(count / sum(samples["answer"]), 3),
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "independently_accepted_results": 0,
            "cost_per_verified_result": None,
            "context_facts": {name: facts_counts[name] for name in ("hits", "misses", "peak_estimated_bytes", "peak_entries")},
            "verified_record_cache": {
                **cached_records, "hit_rate": round(hits / (hits + misses), 6) if hits + misses else None,
                "entries": len(reader.seen), "bytes": reader.size,
            },
            "verified_decision_cache": {
                "hits": product.hits, "misses": product.misses, "bytes": product.size,
            } if product is not None else None,
        }
    finally:
        desk.ledger.close()
        desk.store.close()


def _generated(desk: Desk, symbols: int) -> list[dict[str, Any]]:
    session = desk.data["session"]
    cases = []
    for number in range(symbols):
        part, function = divmod(number, 50)
        kind = ("definition", "affected", "dependencies", "regression")[number % 4]
        key = f"{CORE}#item:big::part{part}::f{function}"
        if number % 11 == 0:
            key += "_not_indexed"
        cases.append({
            "schema_version": "1.0.0", "caller": session["principal"], "purpose": session["purpose"],
            "audience": session["audience"], "destination": "reader", "question": kind, "symbol": key,
            "repositories": [{"id": CORE, "commit": desk.commits[CORE, "r2"],
                              "base": desk.commits[CORE, "r1"] if kind == "regression" else None}],
        })
    return cases


def parity(count: int, seed: int) -> dict[str, Any]:
    """Compare live replay to the full check across seeded synthetic questions and state changes."""
    draw = random.Random(seed)
    changes = ("same", "unrelated_request", "unknown_pin", "expired", "moved_ref", "withdrawn_revision",
               "withdrawn_grant", "revoked_grant", "conflicting_grant", "epoch_advanced")
    cases = Counter()
    accepted = Counter()
    start = time.perf_counter()
    for number, event in enumerate(changes):
        data = generated_world(2)
        path = "src/part0.rs"
        data["grants"][0]["paths"] = [path]
        desk = World(data)
        try:
            access = desk.access()
            engine, now = desk.engine, desk.now
            asks = []
            for _ in range((count + len(changes) - 1 - number) // len(changes)):
                kind = draw.choice(("definition", "affected", "dependencies", "regression", "changes", "gaps"))
                revision = draw.choice(("r1", "r2"))
                base = "r1" if revision == "r2" and kind in {"regression", "changes", "gaps"} else None
                which = draw.choice(("f0", "f1", "missing_symbol"))
                subject = f"{CORE}#item:big::part0::{which}"
                asked = {
                    "schema_version": "1.0.0", "caller": access.principal, "purpose": access.purpose,
                    "audience": access.audience, "destination": "reader", "question": kind, "symbol": subject,
                    "repositories": [{"id": CORE, "commit": desk.commits[CORE, revision],
                                      "base": desk.commits[CORE, base] if base else None}],
                }
                asks.append(asked)
            # Prepare each distinct query once, then apply the same event to its exact recorded result.
            unique = {canonical(asked): asked for asked in asks}
            old = {key: engine.ask(access, asked, now) for key, asked in unique.items()}
            if event == "expired":
                now = "2030-01-01T00:20:00Z"
            elif event == "moved_ref":
                desk.workspace.refs.observe(CORE, "main", "f" * 40, set())
            elif event == "withdrawn_revision":
                desk.workspace.withdraw(CORE, desk.commits[CORE, "r2"])
            elif event == "withdrawn_grant":
                desk.withdraw_right(CORE, path)
            elif event == "revoked_grant":
                for records in desk.grants.values():
                    for record in records:
                        desk.store.revoke(record["envelope"]["digest"])
            elif event == "conflicting_grant":
                desk._grant(data["grants"][0] | {"effect": "prohibit"})
            elif event == "epoch_advanced":
                desk.store.advance_epoch(desk.ledger, "synthetic change")

            for asked in asks:
                earlier = old[canonical(asked)]
                if event == "unrelated_request":
                    asked = asked | {"symbol": "different_symbol"}
                elif event == "unknown_pin":
                    asked = asked | {"repositories": [{"id": CORE, "commit": "f" * 40, "base": None}]}
                outcomes = []
                for full in (True, False):
                    try:
                        engine.check(access, asked, earlier, now, full=full)
                    except ContractError as error:
                        outcomes.append(error.code)
                    else:
                        outcomes.append("current")
                if outcomes[0] != outcomes[1]:
                    raise RuntimeError(f"revalidation parity failed for {event} case {cases[event]}")
                cases[event] += 1
                accepted[event] += outcomes[0] == "current"
        finally:
            desk.ledger.close()
            desk.store.close()
    return {"seed": seed, "cases": sum(cases.values()), "case_counts": dict(cases),
            "current": dict(accepted), "parity_failures": 0, "elapsed_s": round(time.perf_counter() - start, 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=int, default=120)
    parser.add_argument("--parity", action="store_true", help="compare this many full and fast checks")
    parser.add_argument("--seed", type=int, default=234)
    parser.add_argument("--symbols", type=int, default=0, help="generate a repository with this many symbols")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--full-recomputation", action="store_true")
    parser.add_argument("--cold-views", action="store_true", help="clear workspace views before every timed question")
    parser.add_argument("--no-fact-reuse", action="store_true", help="use the existing stage-local citation reader")
    args = parser.parse_args()
    if args.symbols < 0:
        parser.error("--symbols must be non-negative")
    if args.queries < 1:
        parser.error("--queries must be positive")
    options = {"full": args.full_recomputation, "symbols": args.symbols, "cold": args.cold_views,
               "reuse_facts": not args.no_fact_reuse}
    if args.parity:
        result = parity(args.queries, args.seed)
    elif args.profile:
        profiler = cProfile.Profile()
        result = profiler.runcall(measure, args.queries, args.seed, **options)
        profiler.dump_stats(args.profile)
    else:
        result = measure(args.queries, args.seed, **options)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
