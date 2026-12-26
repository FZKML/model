"""Assess Core's published observer table from a local clone. Reads Git objects only.

python -m privacy --git DIR --commit OID [--design today|target]
python -m privacy --git DIR --commit OID --recalculate
"""

import argparse
import json
import re
from collections import Counter
from typing import Any

from repo_index import GitSource

from fzkml_common import ContractError

from . import assess
from .core import CLASSES, load
from .published import MECHANISM, RUNTIME, report


PROFILE = "specs/profiles/pilot-a1.json"
_WEIGHTS = re.compile(r"[Tt]hreshold ([0-9]+) of ([0-9]+), fixed weights ([0-9]+(?:, [0-9]+)*)")


def sharing(runtime: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """The runtime record states these in prose. They must agree with the profile."""
    found = next(filter(None, map(_WEIGHTS.search, runtime["assumptions"])), None)
    roles = profile["roles"]
    if found is None or (int(found[1]), int(found[2])) != (
        roles["release_threshold"], roles["aggregation_recipients"]
    ):
        raise ContractError("sharing_parameters")
    weights = [int(weight) for weight in found[3].split(", ")]
    if len(weights) != roles["training_clients"]:
        raise ContractError("sharing_parameters")
    return {"weights": weights, "recipients": int(found[2]), "threshold": int(found[1])}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--git", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--design", choices=("today", "target"), default="today")
    parser.add_argument("--recalculate", action="store_true", help="check the published numbers")
    arguments = parser.parse_args()
    source = GitSource("github.com/fzkml/fzkml", arguments.git, arguments.commit)
    blobs = {entry.path: entry.oid for entry in source.entries}
    if arguments.recalculate:
        files = {path: json.loads(source.blob(blobs[path])) for path in (CLASSES, MECHANISM, PROFILE)}
        runtime = json.loads(source.blob(blobs[RUNTIME])) if RUNTIME in blobs else None
        print(json.dumps(report(
            files[CLASSES], files[MECHANISM],
            runtime, **(sharing(runtime, files[PROFILE]) if runtime else {}),
        ), indent=2))
        return
    result = assess(load(source.commit, lambda path: source.blob(blobs[path]), arguments.design))
    print(json.dumps({
        "case": result["case"],
        "status": result["status"],
        "findings": Counter(item["code"] for item in result["findings"]),
        "missing_classes": [f["subject"] for f in result["findings"] if f["code"] == "missing_observer_class"],
        "exposed": {row["observer"]: row["exposed"] for row in result["matrix"]},
    }, indent=2))


if __name__ == "__main__":
    main()
