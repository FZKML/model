"""Make the repository importable and refuse network use in this process."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in ("src", "tests"):
    sys.path.insert(0, str(ROOT / entry))

_BLOCKED = {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"}


def _refuse(event: str, _: object) -> None:
    if event in _BLOCKED:
        raise RuntimeError(f"network use refused: {event}")


def install() -> None:
    """Audit hooks cannot be removed, so this holds until the process exits."""
    sys.addaudithook(_refuse)
