"""Compare indexed rights decisions with the original scan on synthetic histories.

Use a database made by ``policy_measure.py build``. Each mode receives its own
copy of the same history so warming, migrations and decisions stay isolated.
Run from the root with ``PYTHONPATH=src:tests:tools python3
 tests/policy_governance_measure.py DATABASE [--checks N] [--sources N]``.
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from fzkml_common.ledger import _EQUAL
from rights_reference import OLD_FIND


def inspect(path: Path) -> dict:
    """Record grant and revocation counts with the actual SQLite planner output."""
    with closing(sqlite3.connect(path)) as db:
        grants, revoked = db.execute(
            "SELECT count(*), sum(json_extract(CAST(body AS TEXT), '$.payload.status') = 'withdrawn') "
            "FROM records WHERE kind = 'rights.grant'"
        ).fetchone()
        indexed = db.execute("EXPLAIN QUERY PLAN " + _EQUAL["identity"], ("rights.grant", "synthetic-source")).fetchall()
        scan = db.execute("EXPLAIN QUERY PLAN " + OLD_FIND, ("rights.grant", "identity", "synthetic-source")).fetchall()
    return {"grants": grants, "withdrawals": revoked, "sqlite": sqlite3.sqlite_version,
            "indexed_plan": [row[3] for row in indexed], "scan_plan": [row[3] for row in scan]}


def measure(source: Path, checks: int, sources: int) -> dict:
    program = Path(__file__).with_name("policy_measure.py")
    report = {}
    with TemporaryDirectory(prefix="rights-benchmark-", dir=source.parent) as folder:
        for mode, flags in (("original", ("--old",)), ("indexed", ())):
            history = Path(folder, mode + ".db")
            shutil.copyfile(source, history)
            result = subprocess.check_output(
                [sys.executable, "-c", "import offline, runpy, sys; offline.install(); sys.argv.pop(0); "
                 "runpy.run_path(sys.argv[0], run_name='__main__')", program, "run", history, *flags, str(checks), str(sources)],
                text=True,
            )
            report[mode] = json.loads(result)
            if mode == "indexed":
                report.update(inspect(history))
    report["decision_parity"] = report["original"]["answers"] == report["indexed"]["answers"]
    report["p95_decide_speedup"] = round(report["original"]["decide_p95_ms"] / report["indexed"]["decide_p95_ms"], 3)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--checks", type=int, default=24)
    parser.add_argument("--sources", type=int, default=6)
    args = parser.parse_args()
    if args.checks < 1 or args.sources < 1:
        parser.error("checks and sources must be positive")
    result = measure(args.database.resolve(strict=True), args.checks, args.sources)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["decision_parity"] else 1


if __name__ == "__main__":
    import offline

    offline.install()
    sys.exit(main())
