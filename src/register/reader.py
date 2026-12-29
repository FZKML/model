"""Read-only boundary for a future authorized register provider."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from fzkml_common import ContractError
from trust_boundary import Authority

from .confirmation import Confirmed, confirm
from .plan import check_profile
from .snapshot import Register, SheetPage, compare_layout, read_register


@dataclass(frozen=True)
class BoundPage:
    register_id: str
    page: SheetPage


class RegisterReader(Protocol):
    """The provider must pin the revision and restrict requests to the confirmed tabs."""

    def pages(self, register_id: str, version: int, tabs: tuple[str, ...]) -> Iterable[BoundPage]: ...


def read_confirmed_register(
    profile: dict[str, Any], authority: Authority, statement: Any, reader: RegisterReader, *,
    authorize: Callable[[Confirmed, tuple[str, ...], str], bool], clock: Callable[[], str],
) -> Register:
    """Return a complete snapshot after live confirmation and separately authorized reads."""
    check_profile(profile)
    tabs = tuple(profile["tabs"])
    allowed_tabs = set(tabs)

    def permitted() -> Confirmed:
        now = clock()
        confirmation = confirm(authority, statement, profile, now)
        if authorize(confirmation, tabs, now) is not True:
            raise ContractError("register_read_denied")
        return confirmation

    pinned = permitted()

    def require_pinned() -> None:
        if permitted() != pinned or tuple(profile["tabs"]) != tabs:
            raise ContractError("snapshot_changed")

    stream = iter(reader.pages(pinned.register_id, pinned.version, tabs))
    received = []
    while True:
        require_pinned()
        try:
            bound = next(stream)
        except StopIteration:
            break
        require_pinned()
        if bound.register_id != pinned.register_id or bound.page.version != pinned.version:
            raise ContractError("snapshot_changed")
        if bound.page.tab not in allowed_tabs:
            raise ContractError("unexpected_tab")
        received.append(bound.page)
    require_pinned()
    snapshot = read_register(pinned.register_id, profile, received)
    if not compare_layout(profile, snapshot)["same"]:
        raise ContractError("incomplete_snapshot")
    return snapshot
