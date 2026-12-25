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

from . import (
    AggregationReading,
    Reading,
    aggregation_contract,
    aggregation_suite,
    answer,
    contract_from_graph,
    grade,
    hand_suite,
    published_aggregation_suite,
    published_suite,
)
from .aggregation import SPEC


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

    def read(path: str) -> bytes:
        return source.blob(blobs[path])

    here = Path(__file__).parent

    def digest_all(*paths: Path) -> str:
        return "sha256:" + hashlib.sha256(b"".join(path.read_bytes() for path in paths)).hexdigest()

    def digest(path: Path) -> str:
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

    own = digest_all(here / "reading.py", here / "aggregation.py")
    identity = {"id": Reading.id, "language": "python", "revision": own, "digest": own}
    configuration = {
        "library_lock": digest(here.parents[1] / "requirements.txt"),
        "toolchain": f"cpython-{platform.python_version()}",
        "flags": [],
        "target": f"{sys.platform}-{platform.machine()}",
    }
    suites = {
        "hand": (hand_suite(contract), Reading(contract)),
        "published": (published_suite(contract, source.commit, read), Reading(contract)),
    }
    if SPEC in blobs:
        pooled, asked = aggregation_contract(read(SPEC)), AggregationReading()
        suites["aggregation"] = aggregation_suite(pooled), asked
        suites["aggregation, published"] = published_aggregation_suite(pooled, source.commit, read), asked
    for name, (suite, implementation) in suites.items():
        run = answer(suite, implementation, identity=identity, configuration=configuration)
        print(name, json.dumps(grade(suite, run, at="2030-01-01T00:00:00Z"), indent=2))


if __name__ == "__main__":
    main()
