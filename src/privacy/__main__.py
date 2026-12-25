"""Assess Core's published observer table from a local clone. Reads Git objects only.

python -m privacy --git DIR --commit OID [--design today|target]
"""

import argparse
import json
from collections import Counter

from repo_index import GitSource

from . import assess
from .core import load


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--git", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--design", choices=("today", "target"), default="today")
    arguments = parser.parse_args()
    source = GitSource("github.com/fzkml/fzkml", arguments.git, arguments.commit)
    blobs = {entry.path: entry.oid for entry in source.entries}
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
