"""Take a snapshot, write the status from it, or check what is written.

  python3 -m programme_status capture --exports DIR --base COMMIT --at TIME
  python3 -m programme_status write
  python3 -m programme_status --check [--base COMMIT]
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, canonical, load, loads

from .report import build, render
from .snapshot import Repository, capture, read_exports, seal_plan

ROOT = Path(__file__).resolve().parents[2]
NAME = "FZKML/model"


def _newest(folder: Path) -> tuple[Path, Record]:
    found = [(load(path.read_bytes()), path) for path in sorted(folder.glob("snapshot-*.json"))]
    if not found:
        raise ContractError("no_snapshot")
    record, path = max(found, key=lambda item: (item[0]["payload"]["captured_at"], item[1].name))
    return path, record


def _outputs(folder: Path) -> tuple[Record, dict[Path, bytes]]:
    path, snapshot = _newest(folder)
    plan = seal_plan(loads((folder / "plan.json").read_bytes()))
    report = build(snapshot, plan)
    return snapshot, {
        path.with_name(path.name.replace("snapshot", "report")): canonical(report) + b"\n",
        folder.parent / "status.md": render(report, plan, NAME).encode(),
    }


def problems(folder: Path, root: Path, base: str | None = None) -> list[str]:
    """What is stale or inconsistent. Without a full clone the history part is reported as not checked."""
    snapshot, outputs = _outputs(folder)
    found = [f"{path.name}: differs from its snapshot and plan" for path, data in outputs.items()
             if not path.is_file() or path.read_bytes() != data]
    facts = snapshot["payload"]
    commit = facts["base"]["commit"]
    if base is not None and base != commit:
        found.append("stale: the snapshot is about another commit")
    try:
        repository = Repository(root)
        reachable = repository.ancestors(commit)
    except ContractError as error:
        return [*found, f"history not checked: {error.code}"]
    for pull in facts["pulls"]:
        ends = {pull["head_commit"], pull["merge_commit"]} - {None}
        if pull["on_base"] is not None and pull["on_base"] != bool(ends & reachable):
            found.append(f"pull request {pull['number']}: history disagrees")
    return found


def _capture(folder: Path, arguments: argparse.Namespace) -> Path:
    target = folder / f"snapshot-{arguments.base[:7]}.json"
    if target.exists():
        raise ContractError("snapshot_exists")
    claims: Any = loads(arguments.acceptances.read_bytes()) if arguments.acceptances else ()
    record = capture(
        read_exports(arguments.exports), Repository(arguments.root), name=f"github.com/{NAME.lower()}", branch="main",
        base=arguments.base, captured_at=arguments.at, plan=seal_plan(loads((folder / "plan.json").read_bytes())),
        acceptances=claims, controls=tuple(path.read_bytes() for path in arguments.controls) if arguments.controls else None,
        levels=[path.read_bytes() for path in arguments.level],
    )
    target.write_bytes(canonical(record) + b"\n")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="programme_status", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", choices=("capture", "write"))
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--exports", type=Path, help="folder written by export.sh")
    parser.add_argument("--base", help="full commit id")
    parser.add_argument("--at", help="when the export was made, YYYY-MM-DDTHH:MM:SSZ")
    parser.add_argument("--acceptances", type=Path)
    parser.add_argument("--controls", type=Path, nargs=2, metavar=("COLLECTOR", "SWITCHED_OFF"))
    parser.add_argument("--level", type=Path, action="append", default=[], help="a readiness.status record")
    parser.add_argument("--folder", type=Path, default=ROOT / "docs" / "programme" / "status")
    parser.add_argument("--root", type=Path, default=ROOT, help="the clone to read history from")
    arguments = parser.parse_args(argv)
    if arguments.check == bool(arguments.action):
        parser.error("give one of capture, write or --check")
    try:
        if arguments.check:
            found = problems(arguments.folder, arguments.root, arguments.base)
            print(json.dumps({"consistent": not found, "problems": found}, indent=2))
            return bool(found)
        if arguments.action == "capture":
            if not (arguments.exports and arguments.base and arguments.at):
                parser.error("capture needs --exports, --base and --at")
            _capture(arguments.folder, arguments)
        for path, data in _outputs(arguments.folder)[1].items():
            path.write_bytes(data)
            print(path.name)
    except (ContractError, OSError) as error:
        print(f"REFUSED {error.code if isinstance(error, ContractError) else 'unreadable_file'}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
