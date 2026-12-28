"""Time questions over invented repositories of growing size. Timings are for one machine only."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from retrieval import Access

from .demo import CORE
from .service import Engine
from .world import World

PER_FILE = 50


def world(symbols: int) -> dict[str, Any]:
    """``symbols`` functions, each calling the one before in its file, and one test for each file."""
    count = -(-symbols // PER_FILE)
    files = {
        "Cargo.toml": ["[package]", 'name = "big"'],
        "src/lib.rs": [f"pub mod part{n};" for n in range(count)],
    }
    for part in range(count):
        lines = ["pub fn f0(x: u64) -> u64 {", "    x", "}"]
        for n in range(1, min(PER_FILE, symbols - part * PER_FILE)):
            lines += [f"pub fn f{n}(x: u64) -> u64 {{", f"    f{n - 1}(x) + {n}", "}"]
        files[f"src/part{part}.rs"] = lines
        files[f"tests/t{part}.rs"] = [
            "#[test]", f"fn last{part}() {{",
            f"    assert_eq!(big::part{part}::f1(1), 2);", "}",
        ]
    edited = [line.replace("    x", "    x + 0") for line in files["src/part0.rs"]]
    return {
        "schema_version": "1.0.0", "now": "2030-01-01T00:01:00Z",
        "session": {
            "principal": "worker:reader", "purpose": "engineering", "audience": "organization",
        },
        "people": [{"id": "worker:reader", "organization": "synthetic-one"}],
        "repositories": [{
            "id": CORE, "features": [], "contracts": [], "rules": [], "obligations": [],
            "claims": {"nodes": [], "edges": []},
            "revisions": [
                {"name": "r1", "files": [{"path": p, "lines": v} for p, v in files.items()]},
                {"name": "r2", "files": [{"path": "src/part0.rs", "lines": edited}]},
            ],
        }],
        "grants": [{
            "repository": CORE, "paths": None, "operations": ["retrieval"],
            "principals": ["worker:reader"], "purposes": ["engineering"], "effect": "permit",
        }],
    }


class _Watched(Access):
    """Adds up the time spent on rights. The rights themselves are checked as always."""

    spent = 0.0
    _holding = False

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        found, seconds = _timed(lambda: super(_Watched, self).permitted(operation, identities, now))
        self.spent += 0 if self._holding else seconds
        return found

    @contextmanager
    def hold(
        self, operations: Iterable[str], identities: Iterable[str], now: str
    ) -> Iterator[None]:
        start, self._holding = time.perf_counter(), True
        with super().hold(operations, identities, now):
            self.spent += time.perf_counter() - start
            self._holding = False
            yield


def _timed(call: Callable[[], Any]) -> tuple[Any, float]:
    start = time.perf_counter()
    result = call()
    return result, time.perf_counter() - start


def measure(symbols: int, repeat: int = 3) -> dict[str, Any]:
    """Cold: no view is built yet. Warm: the median of asking again. Rights are asked every time."""
    made, load = _timed(lambda: World(world(symbols)))
    held, decide = _timed(lambda: made.access("reader"))
    engine: Engine = made.engine
    row: dict[str, Any] = {
        "symbols": symbols, "files": len(made.files), "load_s": round(load, 3),
        "rights_decisions_s": round(decide, 3), "questions": {},
    }
    access = _Watched(
        held.engine, held.principal, held.purpose, held.audience, held.decisions
    )
    for question, base in (("definition", False), ("affected", False), ("regression", True)):
        made.workspace.forget_views()
        asked = {
            "schema_version": "1.0.0", "question": question, "caller": "worker:reader",
            "purpose": "engineering", "audience": "organization", "destination": "reader",
            "repositories": [{
                "id": CORE, "commit": made.commits[CORE, "r2"],
                "base": made.commits[CORE, "r1"] if base else None,
            }],
            "symbol": f"{CORE}#item:big::part0::f0",
        }
        runs = []
        for _ in range(repeat + 1):
            access.spent = 0.0
            answer, seconds = _timed(lambda asked=asked: engine.ask(access, asked, made.now))
            runs.append((seconds, access.spent))
        warm = sorted(runs[1:])[repeat // 2]
        row["questions"][question] = {
            "items": len(answer["payload"]["items"]),
            "cold_s": round(runs[0][0], 3), "cold_without_rights_s": round(runs[0][0] - runs[0][1], 3),
            "warm_s": round(warm[0], 3), "warm_without_rights_s": round(warm[0] - warm[1], 3),
        }
    return row
