"""Build or query an index from a local clone. Reads Git objects only.

python -m repo_index build   --repo github.com/fzkml/fzkml --git DIR --commit OID --out FILE
python -m repo_index find    --repo … --git DIR --commit OID NAME [--dependents] [--rust-context] [--relationships]
python -m repo_index impact  --repo … --git DIR --since OID --commit OID [NAME] [--json]
python -m repo_index drift   --repo … --git DIR --commit OID [--since OID]
python -m repo_index history --repo … --git DIR --commit OID NAME [--limit N]

Each of them keeps extracted facts for the next run with: --cache FILE --cache-access NAME

python -m repo_index cache size     FILE
python -m repo_index cache clear    FILE
python -m repo_index cache withdraw FILE --repo … [--blob OID …]
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical

from . import (
    FactCache,
    GitSource,
    build,
    dangling,
    dependents,
    drift,
    explain,
    history,
)
from .cache import PersistentCache, clear
from .impact import direct_relationships


def _short(key: str) -> str:
    return key.split("#", 1)[1]


def _impact(report: dict[str, Any], name: str | None) -> None:
    wanted = {
        row["symbol"] for row in report["changes"]
        if name is None or _short(row["symbol"]).split(":", 1)[1].endswith(name)
    }
    print(f"{report['from']['commit']} -> {report['to']['commit']}")
    for row in report["changes"]:
        if row["symbol"] in wanted and (name or row["interface"] or row["change"] == "deleted"):
            extra = " interface" if row["interface"] else ""
            if row["renamed_to"]:
                extra += f" -> {_short(row['renamed_to'])}"
            print(f"  {row['change']}{extra}: {_short(row['symbol'])}  ({len(row['reached_by'])} affected)")
    print(f"  changes by kind: {dict(Counter(row['change'] for row in report['changes']))}")
    for group, rows in report["affected"].items():
        mine = [row for row in rows if row["cause"] in wanted]
        by = Counter(row["confidence"] for row in mine)
        print(f"{group}: {len(mine)} {dict(by)}")
        if name:
            for row in sorted(mine, key=lambda r: (r["confidence"], len(r["chain"]), r["symbol"]))[:15]:
                steps = " -> ".join(
                    f"[{step['kind']}] {_short(step['target'])}" for step in row["chain"]
                )
                print(f"  {row['confidence']:9} {_short(row['symbol'])} {steps}")
    print(f"changed public symbols that no test names: {len([k for k in report['untested'] if k in wanted])}")
    for line in report["limitations"]:
        print(f"note: {line}")


def _cache(arguments: argparse.Namespace) -> None:
    if arguments.action == "clear":
        clear(arguments.file)
        return
    if not arguments.file.is_file():
        raise ContractError("not_a_cache")
    cache = PersistentCache(arguments.file, access="command-line", allowed=lambda repository, entry: False)
    if arguments.action == "withdraw":
        if not arguments.repo:
            raise ContractError("repository_required")
        print(json.dumps({"removed": cache.withdraw(arguments.repo, arguments.blob)}))
    else:
        print(json.dumps(cache.size()))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("build", "find", "impact", "drift", "history"):
        sub = commands.add_parser(name)
        for flag in ("--repo", "--git", "--commit"):
            sub.add_argument(flag, required=True)
        sub.add_argument("--cache", type=Path, help="store extracted facts here. Naming it allows the storage")
        sub.add_argument("--cache-access", default="private", help="who may use what is stored")
    keeper = commands.add_parser("cache")
    keeper.add_argument("action", choices=("size", "clear", "withdraw"))
    keeper.add_argument("file", type=Path)
    keeper.add_argument("--repo")
    keeper.add_argument("--blob", action="append")
    commands.choices["build"].add_argument("--out", type=Path)
    commands.choices["find"].add_argument("name")
    commands.choices["find"].add_argument("--dependents", action="store_true")
    commands.choices["find"].add_argument("--rust-context", action="store_true")
    commands.choices["find"].add_argument("--relationships", action="store_true")
    commands.choices["impact"].add_argument("name", nargs="?")
    commands.choices["impact"].add_argument("--since", required=True)
    commands.choices["impact"].add_argument("--json", action="store_true")
    commands.choices["drift"].add_argument("--since")
    commands.choices["history"].add_argument("name")
    commands.choices["history"].add_argument("--limit", type=int, default=10)
    arguments = parser.parse_args()
    if arguments.command == "cache":
        _cache(arguments)
        return
    if arguments.cache is None:
        _run(arguments, FactCache())
        return
    cache = PersistentCache(arguments.cache, access=arguments.cache_access, allowed=lambda repository, entry: True)
    _run(arguments, cache)
    print(json.dumps({"cache": cache.counts()}), file=sys.stderr)


def _run(arguments: argparse.Namespace, cache: FactCache) -> None:

    def at(commit: str) -> Any:
        return build(GitSource(arguments.repo, arguments.git, commit), cache=cache)

    source = GitSource(arguments.repo, arguments.git, arguments.commit)
    if arguments.command == "history":
        commits = source.first_parents(arguments.limit)
        for row in history([at(commit) for commit in reversed(commits)], arguments.name):
            where = f"{row['path']}:{row['span'][0]}" if row["path"] else ""
            print(f"{row['commit'][:12]} {row['event']:17} {_short(row['symbol'])} {where}")
        print(f"note: first parents only, {len(commits)} commits read")
        return
    if arguments.command == "drift":
        for item in dangling(source):
            if not item["elsewhere"]:
                print(f"{item['path']}:{item['line']}: names {item['names']}, which is not tracked")
        if arguments.since:
            for item in drift(at(arguments.since), at(arguments.commit)):
                print(f"{item['path']}:{item['line']}: {item['status']} {_short(item['names'])}")
        return
    index = at(arguments.commit)
    if arguments.command == "impact":
        report = explain(at(arguments.since), index)
        if arguments.json:
            print(json.dumps(report, indent=2))
        else:
            _impact(report, arguments.name)
        return
    if arguments.command == "build":
        if arguments.out:
            arguments.out.write_bytes(canonical(index.document) + b"\n")
        manifest = index.manifest()
        manifest["skipped"] = len(manifest["skipped"])
        print(json.dumps(manifest, indent=2))
        return
    rows = []
    for symbol in index.find(arguments.name):
        row = index.citation(symbol["key"])
        row["tests"] = index.tests_for(symbol["key"])
        row["asserted_in"] = index.asserted_in(symbol["key"])
        if arguments.dependents:
            row["dependents"] = sorted(dependents(index, {symbol["key"]}))
        if arguments.rust_context:
            row["rust_context"] = index.rust_context(symbol["key"])
        if arguments.relationships:
            row["relationships"] = direct_relationships(index, symbol["key"])
        rows.append(row)
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
