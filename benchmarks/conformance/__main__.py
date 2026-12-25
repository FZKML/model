"""Grade the integer reading against hand cases and Core's published vectors.

PYTHONPATH=src:benchmarks python -m conformance --git DIR --commit OID

Reads Git objects only. No product code, proof or verifier runs.
"""

import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

from repo_index import GitSource
from spec_graph.core import load

from . import Reading, answer, contract_from_graph, grade, hand_suite, published_suite


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--git", required=True)
    parser.add_argument("--commit", required=True)
    arguments = parser.parse_args()
    source = GitSource("github.com/fzkml/fzkml", arguments.git, arguments.commit)
    blobs = {entry.path: entry.oid for entry in source.entries}
    contract = contract_from_graph(load(source))
    here = Path(__file__).parent

    def digest(path: Path) -> str:
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

    own = digest(here / "reading.py")
    identity = {"id": Reading.id, "language": "python", "revision": own, "digest": own}
    configuration = {
        "library_lock": digest(here.parents[1] / "requirements.txt"),
        "toolchain": f"cpython-{platform.python_version()}",
        "flags": [],
        "target": f"{sys.platform}-{platform.machine()}",
    }
    suites = {
        "hand": hand_suite(contract),
        "published": published_suite(contract, source.commit, lambda path: source.blob(blobs[path])),
    }
    for name, suite in suites.items():
        run = answer(suite, Reading(contract), identity=identity, configuration=configuration)
        print(name, json.dumps(grade(suite, run, at="2030-01-01T00:00:00Z"), indent=2))


if __name__ == "__main__":
    main()
