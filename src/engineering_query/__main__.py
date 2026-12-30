"""Ask about pinned revisions of an invented world. Offline, with no model.

python3 -m engineering_query ask REQUEST.json [--world FILE] [--json]
python3 -m engineering_query check REQUEST.json ANSWER.json [--world FILE]
python3 -m engineering_query revisions [--world FILE]
python3 -m engineering_query demo
python3 -m engineering_query import-demo
python3 -m engineering_query bench [SYMBOLS ...]

Exit status: 0 answered, 3 abstained, 2 refused.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, load, loads

from .bench import measure
from .demo import WORLD, replay
from .import_example import replay as replay_imports
from .service import checked
from .world import World


def _plain(text: str) -> str:
    """Repository text cannot move the cursor or hide itself in a terminal."""
    return text.encode("unicode_escape").decode("ascii")


def _print(record: dict[str, Any]) -> None:
    payload = record["payload"]
    print(f"{payload['question']}: {payload['status']} ({record['envelope']['decision']['reasons'][0]})")
    for item in payload["items"]:
        cited, about = item["citation"], f" of {item['about']}" if item["about"] else ""
        first, last = cited["span"]
        print(_plain(f"- {item['role']} [{item['status']}] {item['kind']} {item['subject']}{about}"))
        print(_plain(f"    {cited['repository']}@{cited['commit']} {cited['path']}:{first}-{last}"))
        print(f"    blob {cited['blob']} lines {cited['lines']}")
        if item["notes"]:
            print(f"    notes: {', '.join(item['notes'])}")
        for line in (item["text"] or "").split("\n") if item["text"] else ():
            print(f"    | {_plain(line)}")
    for row in payload["findings"]:
        subject = f" {row['subject']}" if row["subject"] else ""
        print(_plain(f"do not assume: {row['code']}{subject} ({row['count']})"))
    for text in payload["limitations"]:
        print(f"note: {_plain(text)}")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="engineering_query", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("ask", "check", "revisions"):
        sub = commands.add_parser(name)
        sub.add_argument("--world", type=Path, default=WORLD)
        if name != "revisions":
            sub.add_argument("request", type=Path)
    commands.choices["ask"].add_argument("--json", action="store_true", help="the sealed record")
    commands.choices["check"].add_argument("answer", type=Path)
    commands.add_parser("demo")
    commands.add_parser("import-demo")
    commands.add_parser("bench").add_argument("symbols", type=int, nargs="*", default=[100, 1000])
    options = parser.parse_args()
    try:
        if options.command in {"demo", "import-demo"}:
            demonstration = replay if options.command == "demo" else replay_imports
            print(json.dumps(demonstration(), indent=2))
            return 0
        if options.command == "bench":
            print(json.dumps([measure(size) for size in options.symbols], indent=2))
            return 0
        world = World.load(options.world.read_bytes())
        if options.command == "revisions":
            for (repository, name), commit in world.commits.items():
                print(f"{repository} {name} {commit}")
            return 0
        request = checked(loads(options.request.read_bytes()))
        access = world.access(request["destination"])
        if options.command == "check":
            world.engine.check(access, request, load(options.answer.read_bytes()), world.now)
            print("still holds")
            return 0
        answer = world.engine.ask(access, request, world.now)
    except ContractError as error:
        # The code only. A message could repeat what was refused.
        print(f"refused: {error.code}", file=sys.stderr)
        return 2
    except OSError:
        print("refused: unreadable_file", file=sys.stderr)
        return 2
    if options.json:
        sys.stdout.buffer.write(canonical(answer) + b"\n")
    else:
        _print(answer)
    return 0 if answer["payload"]["status"] == "answered" else 3


if __name__ == "__main__":
    sys.exit(main())
