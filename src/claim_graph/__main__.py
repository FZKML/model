"""Map Core's published claims to code and tests, from a local clone. Reads Git objects only.

python -m claim_graph --git DIR --commit OID --now TIME [CLAIM]
"""

import argparse
import json
from collections import Counter

from repo_index import GitSource

from .core import load_core
from .trace import traceability


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("claim", nargs="?")
    for flag in ("--git", "--commit", "--now"):
        parser.add_argument(flag, required=True)
    arguments = parser.parse_args()
    source = GitSource("github.com/fzkml/fzkml", arguments.git, arguments.commit)
    blobs = {entry.path: entry.oid for entry in source.entries}
    graph, account = load_core(source.commit, lambda path: source.blob(blobs[path]))
    rows = traceability(graph, arguments.now)
    if arguments.claim:
        print(json.dumps([row for row in rows if row["claim"] == arguments.claim], indent=2))
        return
    print(json.dumps({
        "commit": source.commit,
        "claims": len(rows),
        "gaps": Counter(gap for row in rows for gap in row["gaps"]),
        "why_evidence_does_not_count": Counter(
            item["why_not"] for row in rows for item in row["evidence"]),
        "changed_places": sorted({p["node"] for row in rows for p in row["places"] if p["state"] != "current"}),
        "missing_files": account["missing_files"],
    }, indent=2))


if __name__ == "__main__":
    main()
