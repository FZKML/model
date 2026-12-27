"""Connects the switched-off artifact and log code of #26 to the control cases. It adds no check.

Nothing in the collector uses that code, so its results are about the functions alone. They never change what
the matrix says about the collector.
"""

import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ci_collector import evidence  # type: ignore[import-not-found]
from fzkml_common import ContractError, canonical, sha256

from .interface import Refused, Subject
from .matrix import matrix


def _forward(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except ContractError:
        raise Refused from None


class Evidence(Subject):
    name = "ci_collector_evidence"

    # Not offered: fetch, collect, parse, attribute, bind. Those belong to the collector itself.

    def admit(self, data: bytes, trusted: str | None, claimed: str | None) -> bytes:
        """``claimed`` cannot be passed on: the function has no parameter for it."""
        found: bytes = _forward(lambda: evidence.admit(data, trusted))
        return found

    def expand(self, archive: bytes, max_bytes: int, max_members: int) -> dict[str, bytes]:
        found: dict[str, bytes] = _forward(lambda: evidence.expand(archive, max_bytes=max_bytes, max_members=max_members))
        return found

    def persist(self, chunks: list[bytes], secrets: list[str], write: Callable[[bytes], None]) -> None:
        _forward(lambda: evidence.persist(chunks, secrets, write))

    def finish(self, exit_code: int, telemetry: Callable[[bytes], None]) -> int:
        code: int = evidence.finish(exit_code, telemetry).exit_code
        return code

    def identify(self, assertions: list[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
        found: dict[str, Mapping[str, str]] = _forward(lambda: evidence.identify(assertions))
        return found

    def match(self, fixture: Mapping[str, Any], observed: Mapping[str, Any]) -> None:
        _forward(lambda: evidence.match(fixture, observed))


def main(repository: str, commit: str, created_at: str) -> None:
    adapter = sha256(Path(__file__).read_bytes()).removeprefix("sha256:")
    source = {"repository": repository, "commit": commit, "adapter": f"ci_controls.evidence:{adapter}"}
    record = matrix(Evidence(), created_at=created_at, source=source)
    sys.stdout.buffer.write(canonical(record) + b"\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
