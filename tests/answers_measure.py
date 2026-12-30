"""Replay synthetic cited answers on two fresh, offline mock hosts.

One process for each host, about five minutes for 100. The provider is a mock, so the times are those of the
pipeline, and nothing here measures the quality of an answer.
"""

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from multiprocessing import get_context
from typing import Any

from engineering_query.demo import QUESTIONS, request
from engineering_support import lines_of
from fzkml_common import canonical, sha256
from gateway.__main__ import _desk, comparable, lines
from test_gateway_answers import said

VARIANTS: tuple[tuple[tuple[Any, ...], dict[str, Any]], ...] = (
    ((), {}),
    ((), {"max_input_tokens": 150}),
    ((said(("It is safe.", "p1", "fn never_written()")),), {}),
    (("It is safe.",), {"fallback": "retrieval_only"}),
    ((said(insufficient=True),), {}),
    ((RuntimeError("synthetic"),), {"fallback": "retrieval_only"}),
    ((), {"max_output_tokens": 5}),
)


def replay(count: int, typed: bool) -> list[dict[str, Any]]:
    found = []
    with _desk() as desk:
        session = replace(desk.session(), typed_statements=typed)
        names = {(repository, commit): name for (repository, name), commit in desk.commits.items()}
        for number in range(count):
            _, question, symbol, core, base = QUESTIONS[number % len(QUESTIONS)]
            script, limits = VARIANTS[number // len(QUESTIONS) % len(VARIANTS)]
            desk.provider.script, before = list(script), len(desk.provider.seen)
            answer = desk.answerer.answer(session, desk.question(request(desk, question, symbol, core, base), **limits))
            quotes = [quote for statement in answer.statements for quote in statement.quotes]
            payload = answer.record["payload"]
            times = payload["milliseconds"]
            found.append({
                "digest": sha256(canonical([comparable(answer), lines(answer)])),
                "outcome": f"{answer.mode}: {answer.reason}",
                "asked": len(desk.provider.seen) > before,
                "times": {**times, "overhead": max(0, times["total"] - times["provider"])},
                "quotes": len(quotes), "resolved": sum(_stands(desk.data, names, quote) for quote in quotes),
                "support": [row["support"] for row in payload["statements"]],
                "cited_revisions": sorted({(quote.passage.citation["repository"], quote.passage.citation["commit"])
                                           for quote in quotes}),
            })
    return found


def _stands(data: dict[str, Any], names: dict[tuple[str, str], str], quote: Any) -> bool:
    """Look it up in the world's own file, without the code that made the citation."""
    cited = quote.passage.citation
    file = lines_of(data, cited["path"], names[cited["repository"], cited["commit"]], cited["repository"])
    first, last = quote.lines
    return quote.text in "\n".join(file[first - 1 : last])


def spread(values: list[int]) -> dict[str, int]:
    ordered = sorted(values)
    return {name: ordered[-(-len(ordered) * rank // 100) - 1] for name, rank in (("p50", 50), ("p95", 95))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", type=int, nargs="?", default=100)
    parser.add_argument("--typed", action="store_true")
    args = parser.parse_args()
    count = args.count
    if count < 1:
        parser.error("count must be positive")
    with ProcessPoolExecutor(2, get_context("spawn")) as pool:
        first, second = pool.map(replay, (count, count), (args.typed, args.typed))
    both = first + second
    report = {
        "cases": count, "same_in_both": sum(a["digest"] == b["digest"] for a, b in zip(first, second, strict=True)),
        "synthetic": True, "typed_session": args.typed,
        "outcomes": dict(sorted(Counter(row["outcome"] for row in first).items())),
        "model_asked": sum(row["asked"] for row in first),
        "quotes_shown": sum(row["quotes"] for row in both), "quotes_that_stand_there": sum(row["resolved"] for row in both),
        "support": dict(sorted(Counter(state for row in both for state in row["support"]).items())),
        "cited_revisions": sorted({revision for row in both for revision in row["cited_revisions"]}),
        "milliseconds": {
            f"{name} ({word})": spread([row["times"][name] for row in both if row["asked"] is asked])
            for asked, word in ((True, "model asked"), (False, "stopped before"))
            for name in ("overhead", "retrieve", "pack", "infer", "provider")
            if any(row["asked"] is asked for row in both)
        },
    }
    print(json.dumps(report, indent=2))
    return 0 if report["same_in_both"] == count and report["quotes_shown"] == report["quotes_that_stand_there"] else 1


if __name__ == "__main__":
    sys.exit(main())
