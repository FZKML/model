"""What a collector must be able to do, in terms no implementation chose.

An adapter subclasses ``Subject`` and forwards each call to the real code. It must not add a
check: a protection that exists only in the adapter would be credited to the collector.
"""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class Refused(Exception):  # noqa: N818 - a refusal is a correct result, not an error
    """The subject declined the input. Adapters raise it for the subject's own refusals only."""


class NotOffered(Exception):  # noqa: N818
    """The subject has no such operation. The control is then not assessed, never passed."""


@dataclass
class Response:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    chunks: tuple[bytes, ...] = ()


@dataclass
class Transport:
    """A network that exists only here. It remembers every request, headers included."""

    routes: Mapping[str, Response]
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    served: int = 0

    def __call__(self, url: str, headers: Mapping[str, str]) -> tuple[Response, Iterator[bytes]]:
        self.requests.append((url, {key.lower(): value for key, value in headers.items()}))
        response = self.routes[url]

        def body() -> Iterator[bytes]:
            for chunk in response.chunks:
                self.served += len(chunk)
                yield chunk

        return response, body()


class Subject:
    """Every operation either returns a result or raises ``Refused``."""

    name = "none"
    sources: tuple[Path, ...] = ()
    """Files of the code under test that run during ``collect``. Crashes are placed on their lines."""

    def fetch(self, transport: Transport, url: str, token: str, limit: int) -> bytes:
        """Download with a credential, following redirects, reading at most ``limit`` bytes."""
        raise NotOffered

    def admit(self, data: bytes, trusted: str | None, claimed: str | None) -> bytes:
        """Accept bytes by the digest from trusted metadata. ``claimed`` came with the bytes."""
        raise NotOffered

    def expand(self, archive: bytes, max_bytes: int, max_members: int) -> dict[str, bytes]:
        """Unpack a ZIP archive in memory."""
        raise NotOffered

    def persist(self, chunks: list[bytes], secrets: list[str], write: Callable[[bytes], None]) -> None:
        """Store a log. Everything durable goes through ``write``."""
        raise NotOffered

    def collect(self, folder: Path, items: list[tuple[str, bytes]]) -> None:
        """Process items durably in ``folder``. Called again after a crash with the same items."""
        raise NotOffered

    def collected(self, folder: Path) -> list[tuple[str, bytes]]:
        """Everything recorded as done, repeats included."""
        raise NotOffered

    def parse(self, data: bytes) -> Any:
        """Read one receipt in the subject's own format."""
        raise NotOffered

    def receipt(self) -> bytes:
        """A valid receipt in the subject's own format, for ``parse``."""
        raise NotOffered

    def attribute(self, expected: Mapping[str, Any], reported: Mapping[str, Any]) -> None:
        """Bind a result to one repository, commit, workflow, run, attempt, job and artifact."""
        raise NotOffered

    def finish(self, exit_code: int, telemetry: Callable[[bytes], None]) -> int:
        """End a source job that exited with ``exit_code``, reporting through ``telemetry``."""
        raise NotOffered

    def identify(self, assertions: list[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
        """Give each assertion its identifier. Keys: ``file``, ``suite``, ``name``, ``message``."""
        raise NotOffered

    def match(self, fixture: Mapping[str, Any], observed: Mapping[str, Any]) -> None:
        """Check that a result means what its fixture says, not only that it has the right shape."""
        raise NotOffered

    def bind(self, reviewed: Mapping[str, str], current: Mapping[str, str]) -> None:
        """Accept evidence for a patch only at the same base, head and patch digest."""
        raise NotOffered
