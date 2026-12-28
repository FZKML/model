"""A host for tests about what an answer contains, in which nobody's rights and no model ever change."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fzkml_common import Record, canonical, sha256
from gateway.desk import Desk


def settled(desk: Desk) -> Desk:
    """Remember each check of a right or of the model that passed. The first one is the real one.

    They take most of the time of a question. Never use this where something is withdrawn or expires: those tests,
    the demonstration and the measurement run every check every time.
    """
    real_using, real_qualified = desk.rights.using, desk.gateway.verifier.qualified
    seen: set[Any] = set()

    @contextmanager
    def using(decision: Record, **asked: Any) -> Iterator[Record]:
        key = (decision["envelope"]["digest"], desk.store.epoch, *sorted(asked.items()))
        if key not in seen:
            with real_using(decision, **asked):
                pass
            seen.add(key)
        yield decision

    def qualified(record: Any, attestation: Any, qualification: Any, now: str) -> None:
        key = (sha256(canonical([record, attestation, qualification])), desk.store.epoch, now)
        if key not in seen:
            real_qualified(record, attestation, qualification, now)
            seen.add(key)

    desk.rights.using = using  # type: ignore[assignment,method-assign]
    desk.gateway.verifier.qualified = qualified  # type: ignore[method-assign]
    return desk
