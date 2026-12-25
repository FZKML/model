"""Being able to open a paper is not permission to use it."""

from collections.abc import Iterator
from contextlib import contextmanager

from fzkml_common import ContractError, Record
from policy import RightsEngine

from .catalogue import Catalogue


@contextmanager
def reading(
    catalogue: Catalogue,
    version: str,
    engine: RightsEngine,
    decision: Record | None,
    *,
    principal: str,
    operation: str,
    now: str,
) -> Iterator[Record]:
    """Hold a rights decision for the exact file while its text is used.

    ``access`` in the catalogue plays no part. The catalogue itself holds metadata only.
    """
    identity = catalogue.versions[version]["identity"]
    if identity is None or decision is None:
        raise ContractError("rights_unknown")
    with engine.using(
        decision, principal=principal, operation=operation, identity=identity, now=now
    ) as held:
        yield held
