"""Hard ceilings and the meter that enforces time while parsing."""

import time
from collections.abc import Callable

from fzkml_common import ContractError

CEILINGS = {
    "input_bytes": 8 << 20,
    "expanded_bytes": 64 << 20,
    "compression_ratio": 100,
    "members": 2000,
    "segments": 5000,
    "segment_bytes": 65536,
    "seconds": 10,
}


class Meter:
    def __init__(self, seconds: int, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._monotonic = monotonic
        self._deadline = monotonic() + seconds

    def tick(self) -> None:
        """Call in every loop over input. Parsing in a worker is also killed from outside."""
        if self._monotonic() >= self._deadline:
            raise ContractError("time_exceeded")
