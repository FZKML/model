"""Build or query an index from a local clone. Reads Git objects only.

python -m repo_index build --repo github.com/fzkml/fzkml --git DIR --commit OID --out FILE
python -m repo_index find  --repo … --git DIR --commit OID NAME [--dependents]
"""

import argparse
import json
from pathlib import Path

from fzkml_common import canonical

from . import GitSource, build, dependents


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("build", "find"):
        sub = commands.add_parser(name)
        for flag in ("--repo", "--git", "--commit"):
            sub.add_argument(flag, required=True)
    commands.choices["build"].add_argument("--out", type=Path)
    commands.choices["find"].add_argument("name")
    commands.choices["find"].add_argument("--dependents", action="store_true")
    arguments = parser.parse_args()
    index = build(GitSource(arguments.repo, arguments.git, arguments.commit))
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
        if arguments.dependents:
            row["dependents"] = sorted(dependents(index, {symbol["key"]}))
        rows.append(row)
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
